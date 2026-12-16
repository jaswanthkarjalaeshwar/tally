"""Versioned, user-editable price tables and API-equivalent cost estimates.

Unknown prices stay unknown. Estimates are API-equivalent list prices for
the token counts in the trace; subscription plans are not billed this way.
Recorded costs (written by the agent, for example OpenCode) are reported
separately and never mixed into the estimate.
"""

import glob
import json
import os
import re

from .errors import UsageError
from .util import iso_date, parse_date

STALE_DAYS = 90
DAY = 86400.0
PRICE_DIMS = ("input", "output", "cache_read", "cache_write_5m", "cache_write_1h", "cache_write_30m",
              "cache_write_12h")
DISCLAIMER = ("API-equivalent estimate from list prices for the token counts in the trace. It is not a "
              "bill: subscription plans, free tiers, negotiated discounts and provider-side routing are "
              "billed differently. Recorded cost, when the agent wrote one, is shown separately.")


def default_pricing_dir():
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.normpath(os.path.join(here, "..", "..", "assets", "pricing"))


def validate_table(doc):
    """Return a list of error strings (empty when valid)."""
    errs = []
    if not isinstance(doc, dict):
        return ["table must be a JSON object"]
    if doc.get("schema") != "token-lens.pricing":
        errs.append("schema must be 'token-lens.pricing'")
    if doc.get("currency") != "USD":
        errs.append("currency must be 'USD'")
    if doc.get("unit") != "per_million_tokens":
        errs.append("unit must be 'per_million_tokens'")
    if not isinstance(doc.get("provider"), str) or not doc.get("provider"):
        errs.append("provider must be a non-empty string")
    if parse_date(doc.get("retrieved_at")) is None:
        errs.append("retrieved_at must be a YYYY-MM-DD date")
    srcs = doc.get("sources")
    if not isinstance(srcs, list) or not srcs or not all(isinstance(x, dict) and isinstance(x.get("url"), str) and x["url"].startswith("https://") for x in srcs):
        errs.append("sources must be a non-empty list of {url: https://...}")
    models = doc.get("models")
    if not isinstance(models, list) or not models:
        errs.append("models must be a non-empty list")
        return errs
    seen = set()
    for i, m in enumerate(models):
        where = "models[%d]" % i
        if not isinstance(m, dict):
            errs.append(where + " must be an object")
            continue
        name = m.get("model")
        if not isinstance(name, str) or not name:
            errs.append(where + ".model must be a non-empty string")
            continue
        eff = m.get("effective_from")
        if eff is not None and parse_date(eff) is None:
            errs.append(where + ".effective_from must be YYYY-MM-DD or null")
        key = (name, eff)
        if key in seen:
            errs.append(where + ": duplicate model and effective_from")
        seen.add(key)
        prices = m.get("prices")
        if not isinstance(prices, dict) or "input" not in prices or "output" not in prices:
            errs.append(where + ".prices needs at least input and output")
            continue
        for k, v in prices.items():
            if k not in PRICE_DIMS:
                errs.append("%s.prices.%s is not a known dimension" % (where, k))
            elif v is not None and (not isinstance(v, (int, float)) or isinstance(v, bool) or v < 0):
                errs.append("%s.prices.%s must be a non-negative number or null" % (where, k))
        for opt in ("fast", "long_context"):
            if opt in m and m[opt] is not None and not isinstance(m[opt], dict):
                errs.append("%s.%s must be an object or null" % (where, opt))
        lc = m.get("long_context")
        if isinstance(lc, dict):
            if not isinstance(lc.get("threshold_prompt_tokens"), int) or not isinstance(lc.get("prices"), dict):
                errs.append(where + ".long_context needs threshold_prompt_tokens and prices")
        aliases = m.get("aliases", [])
        if not isinstance(aliases, list) or not all(isinstance(a, str) for a in aliases):
            errs.append(where + ".aliases must be a list of strings")
    return errs


def load_tables(paths=None):
    """Load price tables. paths=None loads the bundled tables."""
    files = []
    if not paths:
        files = sorted(glob.glob(os.path.join(default_pricing_dir(), "*.json")))
    else:
        for p in paths:
            if os.path.isdir(p):
                raise UsageError("--pricing expects a JSON file, not a directory: %s" % p)
            files.append(p)
    tables = []
    for f in files:
        try:
            with open(f, "r", encoding="utf-8") as fh:
                doc = json.load(fh)
        except (OSError, ValueError) as exc:
            raise UsageError("cannot read price table %s: %s" % (os.path.basename(f), exc.__class__.__name__))
        errs = validate_table(doc)
        if errs:
            raise UsageError("invalid price table %s: %s" % (os.path.basename(f), "; ".join(errs[:5])))
        doc["_ref"] = os.path.basename(f)
        doc["_bundled"] = not paths
        tables.append(doc)
    return tables


_DATE_SUFFIX = re.compile(r"(-\d{8}|@\d{8}|-v\d+:\d+|:\d+)$")
_PREFIXES = ("anthropic/", "openai/", "us.anthropic.", "eu.anthropic.", "apac.anthropic.",
             "global.anthropic.", "anthropic.", "opencode/")


def normalize_model(model):
    if not isinstance(model, str):
        return None
    m = model.strip().lower()
    for p in _PREFIXES:
        if m.startswith(p):
            m = m[len(p):]
    m = m.replace("[1m]", "")
    for _ in range(3):
        new = _DATE_SUFFIX.sub("", m)
        if new == m:
            break
        m = new
    return m


class PriceBook:
    def __init__(self, tables):
        self.tables = tables
        self.exact = {}
        self.prefix = []
        for t in tables:
            for m in t["models"]:
                for name in [m["model"]] + list(m.get("aliases", [])):
                    n = name.lower()
                    if n.endswith("*"):
                        self.prefix.append((n[:-1], m, t))
                    else:
                        self.exact.setdefault(n, []).append((m, t))
        self.prefix.sort(key=lambda x: -len(x[0]))

    def lookup(self, model, ts=None):
        n = normalize_model(model)
        if not n:
            return None
        cands = self.exact.get(n)
        if not cands:
            for pre, m, t in self.prefix:
                if n.startswith(pre):
                    cands = [(m, t)]
                    break
        if not cands:
            return None
        if len(cands) == 1 or ts is None:
            return cands[-1]
        dated = sorted(cands, key=lambda c: parse_date(c[0].get("effective_from")) or 0)
        chosen = dated[0]
        for c in dated:
            eff = parse_date(c[0].get("effective_from"))
            if eff is None or eff <= ts:
                chosen = c
        return chosen


def _rate(prices, dim):
    v = prices.get(dim)
    return None if v is None else float(v)


def price_record(entry, table, usage, long_context="auto"):
    """Cost of one usage record. Returns (usd or None, components dict, flags set).

    long_context: "auto" applies the long-context tier when the prompt exceeds the threshold
    (only valid for a single request), "never" and "force" are used for usage that may combine
    several requests (cumulative deltas), where the tier cannot be decided.
    """
    flags = set()
    prices = dict(entry["prices"])
    prompt = usage.prompt_total() or 0
    lc = entry.get("long_context")
    if isinstance(lc, dict) and long_context != "never" and (
            long_context == "force" or prompt > lc["threshold_prompt_tokens"]):
        prices.update(lc["prices"])
        flags.add("long_context")
    mult_in = mult_out = 1.0
    if usage.speed and usage.speed.lower() == "fast":
        fast = entry.get("fast")
        if isinstance(fast, dict) and prices.get("input") and prices.get("output"):
            mult_in = float(fast["input"]) / float(entry["prices"]["input"])
            mult_out = float(fast["output"]) / float(entry["prices"]["output"])
            flags.add("fast_mode")
        else:
            flags.add("fast_mode_unpriced")
    geo = (usage.inference_geo or "").lower()
    gm = entry.get("inference_geo_multipliers") or {}
    if geo and geo in gm:
        mult_in *= float(gm[geo])
        mult_out *= float(gm[geo])
        flags.add("inference_geo_" + geo)
    comps = {}
    missing = []

    def add(dim_name, tokens, rate_dim, mult):
        if not tokens:
            return
        r = _rate(prices, rate_dim)
        if r is None:
            missing.append(rate_dim)
            return
        comps[dim_name] = comps.get(dim_name, 0.0) + tokens * r * mult / 1e6

    add("input", usage.input_uncached, "input", mult_in)
    add("cache_read", usage.cache_read, "cache_read", mult_in)
    cw = usage.cache_write or 0
    if cw:
        default_dim = table.get("default_cache_write", "cache_write_5m")
        w5 = usage.cache_write_5m or 0
        w1 = usage.cache_write_1h or 0
        if w5 or w1:
            add("cache_write", w5, "cache_write_5m", mult_in)
            add("cache_write", w1, "cache_write_1h", mult_in)
            rest = cw - w5 - w1
            if rest > 0:
                add("cache_write", rest, default_dim, mult_in)
                flags.add("cache_write_ttl_assumed")
        else:
            add("cache_write", cw, default_dim, mult_in)
            flags.add("cache_write_ttl_assumed")
    out = usage.output_total or 0
    if usage.reasoning_relation == "separate" and usage.reasoning:
        out += usage.reasoning
    add("output", out, "output", mult_out)
    if usage.web_search_requests and table.get("per_request", {}).get("web_search") is not None:
        comps["web_search"] = usage.web_search_requests * float(table["per_request"]["web_search"])
    if missing:
        flags.add("missing_rate:" + ",".join(sorted(set(missing))))
        return None, comps, flags
    return sum(comps.values()), comps, flags


def estimate(sessions, book, warnings):
    by_model = {}
    total = 0.0
    priced = unpriced = 0
    unpriced_models = {}
    lower_bound = False
    flags_count = {}
    dims = {}
    stale = uncovered = 0
    used_tables = {}
    recorded_total = 0.0
    recorded_records = 0
    session_dates = []
    high_extra = 0.0
    ambiguous = 0
    unknown_records = 0
    unknown_lower = False
    for s in sessions:
        for ev in s.events:
            if ev.kind not in ("request", "usage_increment") or ev.usage is None:
                continue
            if ev.recorded_cost is not None:
                recorded_total += ev.recorded_cost
                recorded_records += 1
            if ev.ts is not None:
                session_dates.append(ev.ts)
            hit = book.lookup(ev.model, ev.ts) if book else None
            if hit is None:
                unpriced += 1
                key = ev.model or "unknown"
                unpriced_models[key] = unpriced_models.get(key, 0) + 1
                continue
            entry, table = hit
            u = ev.usage
            if u.input_uncached is None or u.output_total is None or u.cache_read is None:
                unknown_records += 1
                if u.input_uncached is None or u.output_total is None:
                    unknown_lower = True
            single = ev.kind == "request" or bool((ev.info or {}).get("single_request"))
            lc = entry.get("long_context")
            if not single and isinstance(lc, dict) and (u.prompt_total() or 0) > lc["threshold_prompt_tokens"]:
                usd, comps, flags = price_record(entry, table, u, long_context="never")
                usd_long, _c, _f = price_record(entry, table, u, long_context="force")
                if usd is not None and usd_long is not None:
                    high_extra += usd_long - usd
                ambiguous += 1
                flags.add("long_context_unresolved")
            else:
                usd, comps, flags = price_record(entry, table, u)
            for f in flags:
                flags_count[f] = flags_count.get(f, 0) + 1
            if usd is None:
                unpriced += 1
                key = ev.model or "unknown"
                unpriced_models[key] = unpriced_models.get(key, 0) + 1
                continue
            if "fast_mode_unpriced" in flags:
                lower_bound = True
            priced += 1
            total += usd
            row = by_model.setdefault(entry["model"], {"model": entry["model"], "records": 0, "usd": 0.0,
                                                       "table": table["_ref"]})
            row["records"] += 1
            row["usd"] += usd
            for k, v in comps.items():
                dims[k] = dims.get(k, 0.0) + v
            used_tables[table["_ref"]] = table
            verified = parse_date(table["retrieved_at"])
            eff = parse_date(entry.get("effective_from"))
            if ev.ts is not None and verified is not None:
                if ev.ts - verified > STALE_DAYS * DAY:
                    stale += 1
                if eff is not None and ev.ts < eff:
                    uncovered += 1
                elif eff is None and verified - ev.ts > STALE_DAYS * DAY:
                    uncovered += 1
    if stale:
        warnings.add("pricing_stale", "%d priced record(s) are more than %d days newer than the price table "
                     "verification date; prices may have changed" % (stale, STALE_DAYS))
    if uncovered:
        warnings.add("pricing_not_covering_session", "%d priced record(s) predate the price table's verified "
                     "range by more than %d days; prices at that time are not verified" % (uncovered, STALE_DAYS))
    if ambiguous:
        warnings.add("long_context_unresolved", "%d usage increment(s) combine several requests and exceed a "
                     "long-context threshold in total; priced at standard rates, with the long-context price as "
                     "the upper end of the range (total_usd_high)" % ambiguous)
    if unknown_records:
        warnings.add("unknown_token_counts", "%d priced record(s) have unknown input, output or cache-read counts; "
                     "the estimate covers known counts only" % unknown_records)
    if unpriced_models:
        warnings.add("unknown_price", "no verified price for model(s): %s; their cost stays unknown"
                     % ", ".join(sorted(unpriced_models)))
    assumptions = []
    if flags_count.get("cache_write_ttl_assumed"):
        assumptions.append("cache writes without a TTL breakdown are priced at the table's default write "
                           "rate (Anthropic: 5-minute; OpenAI: 30-minute)")
    if flags_count.get("fast_mode_unpriced"):
        assumptions.append("fast-mode records lacking fast prices were priced at standard rates; the total is a "
                           "lower bound")
    if any(s.provider == "codex" for s in sessions):
        assumptions.append("Codex traces do not record the OpenAI service tier; Standard rates are used")
    if any(s.provider == "opencode" for s in sessions):
        assumptions.append("OpenCode reasoning tokens are additional to output and priced at the output rate, "
                           "as OpenCode itself does")
    complete = unpriced == 0 and priced > 0 and unknown_records == 0 and ambiguous == 0
    return {
        "currency": "USD",
        "disclaimer": DISCLAIMER,
        "recorded": {
            "total_usd": round(recorded_total, 9) if recorded_records else None,
            "records_with_cost": recorded_records,
            "source": "cost written by the agent in the trace (OpenCode message cost; Claude Code costUSD in "
                      "older versions)" if recorded_records else None,
        },
        "estimate": {
            "total_usd": round(total, 9) if priced else None,
            "total_usd_high": round(total + high_extra, 9) if priced and ambiguous else None,
            "complete": complete,
            "lower_bound": bool(lower_bound or unpriced or unknown_lower or ambiguous),
            "records_with_unknown_counts": unknown_records,
            "priced_records": priced,
            "unpriced_records": unpriced,
            "unpriced_models": dict(sorted(unpriced_models.items())),
            "by_model": [dict(r, usd=round(r["usd"], 9)) for r in sorted(by_model.values(), key=lambda r: -r["usd"])],
            "by_dimension": {k: round(v, 9) for k, v in sorted(dims.items())},
            "modifiers_applied": dict(sorted(flags_count.items())),
            "assumptions": assumptions,
            "tables": [{"ref": t["_ref"], "provider": t["provider"], "retrieved_at": t["retrieved_at"],
                        "bundled": t["_bundled"]} for _, t in sorted(used_tables.items())],
            "session_dates": {"first": iso_date(min(session_dates)) if session_dates else None,
                              "last": iso_date(max(session_dates)) if session_dates else None},
        },
    }


def show(tables):
    out = []
    for t in tables:
        out.append({
            "ref": t["_ref"], "provider": t["provider"], "retrieved_at": t["retrieved_at"],
            "sources": [x["url"] for x in t["sources"]],
            "models": [{"model": m["model"], "effective_from": m.get("effective_from"),
                        "prices": m["prices"], "fast": m.get("fast"), "long_context": m.get("long_context"),
                        "inference_geo_multipliers": m.get("inference_geo_multipliers"),
                        "status": m.get("status")} for m in t["models"]],
            "notes": t.get("notes", []),
        })
    return out
