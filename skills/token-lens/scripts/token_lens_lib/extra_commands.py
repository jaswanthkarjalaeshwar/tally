"""compare, simulate, forecast and discover commands."""

import json
import os
import re

from . import analyze, pricing
from .errors import EXIT_OK, BlockedError, UsageError
from .inputs import check_input_file, credential_reason, is_broad_root
from .schema import validate_report
from .util import describe, iso, ratio

SCENARIOS = ("remove_duplicate_reads", "trim_oversized_results", "avoid_cache_expiry",
             "reduce_failed_retries", "dedupe_subagent_tasks")


def register(sub, output_opts, analysis_opts):
    sp = sub.add_parser("compare", help="compare two or more sessions side by side")
    sp.add_argument("inputs", nargs="+", metavar="TRACE_OR_REPORT",
                    help="trace files, TokenLens JSON reports, or DB#SESSION for OpenCode")
    sp.add_argument("--assume-comparable", action="store_true",
                    help="state that the sessions attempted comparable tasks (user claim)")
    analysis_opts(sp)
    output_opts(sp)
    sp = sub.add_parser("simulate", help="counterfactual savings ranges under explicit assumptions")
    sp.add_argument("paths", nargs="+", metavar="PATH")
    sp.add_argument("--scenario", action="append", choices=SCENARIOS, help="scenario (repeatable; default all)")
    sp.add_argument("--assume", action="append", default=[], metavar="KEY=VALUE",
                    help="assumption override: max_result_chars, avoidable_share")
    analysis_opts(sp)
    output_opts(sp)
    sp = sub.add_parser("forecast", help="project tokens and cost for future sessions from observed ones")
    sp.add_argument("inputs", nargs="+", metavar="TRACE_OR_REPORT")
    sp.add_argument("--sessions", type=int, default=10, help="number of future sessions to project (default 10)")
    analysis_opts(sp)
    output_opts(sp)
    sp = sub.add_parser("discover", help="list candidate session files for one project (metadata only)")
    sp.add_argument("--provider", required=True, choices=("claude-code", "codex", "opencode"))
    sp.add_argument("--project-dir", default=".", help="project folder (default: current directory)")
    sp.add_argument("--limit", type=int, default=10)
    sp.add_argument("--store-root", help="override the provider's session store location")
    sp.add_argument("--match-cwd", action="store_true",
                    help="codex only: read the first line of each candidate to match session_meta.cwd")
    sp.add_argument("--allow-broad-root", action="store_true")
    output_opts(sp)


# ------------------------------------------------------------------ helpers

def _opts(args, paths):
    from .cli import _opts_from, _validate_numbers
    o = _opts_from(args)
    o["paths"] = paths
    _validate_numbers(o)
    return o


def _load_report(path):
    real, _ = check_input_file(path, 256 * 1024 * 1024)
    try:
        with open(real, "r", encoding="utf-8") as fh:
            doc = json.load(fh)
    except ValueError:
        return None
    if not isinstance(doc, dict) or doc.get("schema") != "token-lens.report":
        return None
    errs = validate_report(doc)
    if errs or "usage" not in doc:
        raise UsageError("%s is a TokenLens report that does not validate or lacks analysis sections: %s"
                         % (os.path.basename(path), "; ".join(errs[:3]) or "no usage section"))
    return doc


def _is_json_doc(path):
    try:
        with open(path, "rb") as fh:
            head = fh.read(4096).lstrip()
        return head.startswith(b"{") and b'"schema"' in head and b"token-lens.report" in head
    except OSError:
        return False


def _analyze_one(args, item):
    """Analyze one input: a trace, a TokenLens report, or DB#SESSION. Returns (report, label, kind)."""
    path, session = item, None
    if "#" in item and not os.path.exists(item):
        path, _, session = item.rpartition("#")
    # Boundary checks first: a refused path is never opened, not even to sniff it.
    check_input_file(path, 64 * 1024 ** 3)
    if not os.path.isdir(path) and _is_json_doc(path):
        rep = _load_report(path)
        if rep is not None:
            return rep, os.path.basename(path), "report (untrusted, validated)"
    o = _opts(args, [path])
    if session:
        o["session"] = session
    rep, _code, _ctx = analyze.run(o)
    return rep, os.path.basename(path) + ("#" + session if session else ""), "trace"


def _base_report(command, args, reports, extra_scope=None):
    from .cli import simple_report
    rep = simple_report(command, args.deterministic)
    rep["scope"] = dict({"command": command}, **(extra_scope or {}))
    inputs = []
    for r in reports:
        for i in r.get("inputs", []):
            item = dict(i)
            item["id"] = "in-%d" % (len(inputs) + 1)
            inputs.append(item)
    rep["inputs"] = inputs
    reasons = []
    for r in reports:
        if r["status"]["state"] != "complete":
            reasons.extend(r["status"]["reasons"])
        rep["warnings"].extend(r.get("warnings", []))
    if reasons:
        rep["status"] = {"state": "partial", "reasons": sorted(set(reasons))}
    return rep


# ------------------------------------------------------------------ compare

METRICS = ("tokens_processed", "input_uncached", "cache_read", "cache_write", "output_total", "requests",
           "estimated_cost_usd", "wall_clock_s", "active_s", "tool_calls", "tool_error_rate",
           "cache_read_share", "findings", "completed_turns", "verified_outcomes", "subagents")


def cmd_compare(args):
    if len(args.inputs) < 2:
        raise UsageError("compare needs at least two inputs")
    reps, rows = [], []
    for item in args.inputs:
        rep, label, kind = _analyze_one(args, item)
        reps.append(rep)
        rows.append({"label": label, "source": kind, "metrics": analyze.headline(rep)})
    base = rows[0]["metrics"]
    deltas = []
    for row in rows[1:]:
        d = {"label": row["label"], "vs": rows[0]["label"], "metrics": {}}
        for k in METRICS:
            a, b = base.get(k), row["metrics"].get(k)
            if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                d["metrics"][k] = {"delta": round(b - a, 6), "relative": ratio(b - a, a)}
        deltas.append(d)
    notes = []
    models = {tuple(r["metrics"]["models"]) for r in rows}
    if len(models) > 1:
        notes.append("sessions used different models")
    if any(r["metrics"]["cost_complete"] is False for r in rows):
        notes.append("at least one cost estimate is incomplete (unpriced models)")
    if not any(r["metrics"].get("verified_outcomes") is not None for r in rows):
        notes.append("no outcome ledgers supplied; task quality is not measured")
    verdict = None
    if args.assume_comparable:
        cheapest = min(rows, key=lambda r: r["metrics"]["tokens_processed"] or float("inf"))
        verdict = {"lowest_tokens": cheapest["label"], "basis": "user_claim",
                   "note": "Lower token use only. Quality was not assessed by TokenLens; comparability is the "
                           "user's claim."}
    rep = _base_report("compare", args, reps, {"inputs": [r["label"] for r in rows],
                                               "assume_comparable": bool(args.assume_comparable)})
    rep["comparison"] = {
        "sessions": rows,
        "deltas_vs_first": deltas,
        "comparability": {"established": False, "assumed_by_user": bool(args.assume_comparable), "notes": notes},
        "verdict": verdict,
    }
    rep["summary"] = {"sessions": len(rows), "verdict": "none (comparability not established)" if verdict is None
                      else "lowest tokens: %s (user-assumed comparable)" % verdict["lowest_tokens"]}
    rep["unresolved_questions"] = ["Were the sessions attempting comparable tasks with comparable results? "
                                   "Token data alone cannot show which session was better."]
    return rep, EXIT_OK


# ----------------------------------------------------------------- simulate

def _assumptions(args):
    out = {"max_result_chars": 20000.0, "avoidable_share": 1.0}
    for kv in args.assume or []:
        k, sep, v = kv.partition("=")
        if not sep or k not in out:
            raise UsageError("--assume expects max_result_chars=N or avoidable_share=0..1")
        try:
            out[k] = float(v)
        except ValueError:
            raise UsageError("--assume %s needs a number" % k)
    if not 0 <= out["avoidable_share"] <= 1:
        raise UsageError("avoidable_share must be between 0 and 1")
    return out


def _rates(rep):
    """Rates (USD per token) of the model with the most processed tokens, from the bundled or given tables."""
    by_model = rep["usage"]["by_model"]
    if not by_model:
        return None, None
    model = by_model[0]["model"]
    try:
        book = pricing.PriceBook(pricing.load_tables(rep.get("_pricing_paths")))
    except UsageError:
        return model, None
    hit = book.lookup(model)
    if not hit:
        return model, None
    p = hit[0]["prices"]
    dflt = hit[1].get("default_cache_write", "cache_write_5m")
    return model, {k: (p.get(v) / 1e6 if p.get(v) is not None else None)
                   for k, v in (("input", "input"), ("output", "output"), ("cache_read", "cache_read"),
                                ("cache_write", dflt))}


def _usd(tokens, rate):
    return None if tokens is None or rate is None else round(tokens * rate, 9)


def cmd_simulate(args):
    a = _assumptions(args)
    o = _opts(args, args.paths)
    rep, _code, _ctx = analyze.run(o)
    rep["_pricing_paths"] = o.get("pricing")
    model, r = _rates(rep)
    rep.pop("_pricing_paths", None)
    chosen = args.scenario or list(SCENARIOS)
    out = []
    fs = rep["findings"]

    def cat(name):
        return [f for f in fs if f["category"] == name]

    for sc in chosen:
        item = {"scenario": sc, "label": "counterfactual estimate, not a guaranteed saving", "basis": "assumption",
                "assumptions": [], "findings": [], "tokens": None, "usd": None}
        if sc == "remove_duplicate_reads":
            rows = cat("duplicate_read")
            low = sum(f["details"]["repeated_tokens_approx"]["low"] for f in rows)
            high = sum(f["details"]["repeated_tokens_approx"]["high"] + f["details"]["carried_tokens_approx"]["high"]
                       for f in rows)
            item["assumptions"] = ["each repeated read would have been skipped",
                                   "low: the repeated content is not added once (priced as cache reads)",
                                   "high: it is also not carried by later requests until compaction (priced as "
                                   "uncached input once plus cache reads)"]
            item["tokens"] = {"low": low, "high": high}
            if r:
                item["usd"] = {"low": _usd(low, r["cache_read"]),
                               "high": _round_sum(_usd(sum(f["details"]["repeated_tokens_approx"]["high"] for f in rows), r["input"]),
                                                  _usd(sum(f["details"]["carried_tokens_approx"]["high"] for f in rows), r["cache_read"]))}
        elif sc == "trim_oversized_results":
            cap = a["max_result_chars"]
            rows = cat("oversized_tool_result")
            excess = [max(0, f["details"]["result_chars"] - cap) for f in rows]
            low = int(sum(x / 4 for x in excess))
            high = int(sum(x / 3 * (1 + f["details"]["later_requests_in_context"]) for x, f in zip(excess, rows)))
            item["assumptions"] = ["tool results are capped at %d characters without losing needed information" % cap,
                                   "low: excess characters / 4 counted once; high: excess characters / 3 carried "
                                   "by every later request before compaction"]
            item["tokens"] = {"low": low, "high": high}
            if r:
                item["usd"] = {"low": _usd(low, r["cache_read"]), "high": _usd(high, r["input"])}
        elif sc == "avoid_cache_expiry":
            rows = cat("cache_expiry")
            rebuilt = sum(f["details"]["rebuilt_tokens"] for f in rows)
            share = a["avoidable_share"]
            item["assumptions"] = ["%.0f%% of the idle-gap cache rebuilds could be avoided (keep-alive or a longer "
                                   "cache lifetime)" % (share * 100),
                                   "saving per token = write (or uncached input) price minus cache read price",
                                   "low assumes half of that share"]
            item["tokens"] = {"low": int(rebuilt * share * 0.5), "high": int(rebuilt * share)}
            if r and r["cache_read"] is not None:
                per = (r["cache_write"] if r["cache_write"] is not None else r["input"]) - r["cache_read"]
                item["usd"] = {"low": _usd(rebuilt * share * 0.5, per), "high": _usd(rebuilt * share, per)}
        elif sc == "reduce_failed_retries":
            rows = [f for f in cat("repeated_tool_failure") if "failures" in f["details"]]
            extra = sum(f["details"]["failures"] - 1 for f in rows)
            reqs = rep["usage"]["by_turn"].get("processed_total_stats") or {}
            per_req = None
            tot = rep["usage"]["totals"]
            if tot["records"]:
                per_req = (tot["processed_total"] or 0) / tot["records"]
            item["assumptions"] = ["each repeated identical failure after the first would not have happened",
                                   "low: 1,000 tokens per avoided call; high: one average request per avoided call"]
            item["tokens"] = {"low": extra * 1000, "high": int(extra * (per_req or 1000))}
            _ = reqs
            if r:
                item["usd"] = {"low": _usd(extra * 1000, r["cache_read"]), "high": _usd(extra * (per_req or 1000), r["input"])}
        elif sc == "dedupe_subagent_tasks":
            rows = [f for f in cat("duplicate_subagent_task") if "delegations" in f["details"]]
            extra = sum(f["details"]["delegations"] - 1 for f in rows)
            subs = rep["coordination"]["subagents"]
            avg = (sum(s["processed_tokens"] for s in subs) / len(subs)) if subs else 0
            item["assumptions"] = ["each repeated identical delegation would have reused the first result",
                                   "high: one average subagent's tokens per avoided delegation; low: half"]
            item["tokens"] = {"low": int(extra * avg * 0.5), "high": int(extra * avg)}
            if r:
                item["usd"] = {"low": _usd(extra * avg * 0.5, r["cache_read"]), "high": _usd(extra * avg, r["input"])}
        item["findings"] = [f["id"] for f in fs if _scenario_category(sc) == f["category"]]
        out.append(item)
    rep["simulation"] = {"pricing_model": model, "rates_per_million": {k: (v * 1e6 if v is not None else None)
                                                                       for k, v in (r or {}).items()},
                         "assumption_values": a, "scenarios": out,
                         "note": "Counterfactual ranges under the stated assumptions. They are not guaranteed "
                                 "savings and do not account for effects on task quality."}
    rep["scope"]["command"] = "simulate"
    rep["summary"]["simulation"] = {s["scenario"]: s["tokens"] for s in out}
    return rep, EXIT_OK


def _round_sum(a, b):
    if a is None or b is None:
        return None
    return round(a + b, 9)


def _scenario_category(sc):
    return {"remove_duplicate_reads": "duplicate_read", "trim_oversized_results": "oversized_tool_result",
            "avoid_cache_expiry": "cache_expiry", "reduce_failed_retries": "repeated_tool_failure",
            "dedupe_subagent_tasks": "duplicate_subagent_task"}[sc]


# ----------------------------------------------------------------- forecast

def cmd_forecast(args):
    if args.sessions <= 0:
        raise UsageError("--sessions must be positive")
    reps, samples = [], []
    for item in args.inputs:
        rep, label, kind = _analyze_one(args, item)
        reps.append(rep)
        h = analyze.headline(rep)
        samples.append({"label": label, "tokens_processed": h["tokens_processed"], "estimated_cost_usd": h["estimated_cost_usd"],
                        "cost_complete": h["cost_complete"], "active_s": h["active_s"]})
    rep = _base_report("forecast", args, reps, {"inputs": [s["label"] for s in samples], "sessions": args.sessions})
    n = len(samples)
    fc = {"sample_size": n, "projected_sessions": args.sessions, "samples": samples,
          "assumptions": ["future sessions resemble the observed ones in task mix, models and behaviour",
                          "prices stay as in the price tables used",
                          "no rate-limit, reset or subscription-quota modelling"],
          "metrics": {}}
    if n < 2:
        fc["note"] = "At least two sessions are needed for a spread; no projection made."
        rep["status"] = {"state": "partial", "reasons": ["forecast needs at least two sessions"]}
    else:
        for key in ("tokens_processed", "estimated_cost_usd", "active_s"):
            vals = [s[key] for s in samples if s[key] is not None]
            if len(vals) < 2:
                fc["metrics"][key] = None
                continue
            d = describe(vals)
            k = args.sessions
            if len(vals) >= 5:
                lo, hi, basis = d["p10"] * k, d["p90"] * k, "10th to 90th percentile of observed sessions"
            else:
                lo, hi, basis = d["min"] * k, d["max"] * k, "min to max of observed sessions (small sample)"
            fc["metrics"][key] = {"per_session": d, "projected_total": {"low": round(lo, 6), "expected": round(d["mean"] * k, 6),
                                                                         "high": round(hi, 6)}, "range_basis": basis}
        if n < 5:
            rep["warnings"].append({"code": "small_sample", "message": "forecast based on %d sessions; ranges are "
                                    "min to max and very uncertain" % n})
        if any(s["cost_complete"] is False for s in samples):
            rep["warnings"].append({"code": "incomplete_cost", "message": "some sessions have unpriced models; cost "
                                    "projections cover priced records only"})
    rep["forecast"] = fc
    rep["summary"] = {"sample_size": n, "projected_sessions": args.sessions,
                      "expected_tokens": (fc["metrics"].get("tokens_processed") or {}).get("projected_total", {}).get("expected")
                      if fc["metrics"] else None}
    return rep, EXIT_OK


# ----------------------------------------------------------------- discover

def encode_claude_project(path):
    """Candidate Claude Code project folder names for a path (lossy encodings; matched, never decoded)."""
    p = os.path.abspath(path)
    strict = re.sub(r"[\\/:\s.]", "-", p)
    broad = re.sub(r"[^A-Za-z0-9-]", "-", p)
    return sorted({strict, broad})


def _meta_row(path, ref, extra=None):
    st = os.lstat(path)
    row = {"ref": ref, "path": _tilde(path), "bytes": st.st_size, "modified": iso(st.st_mtime)}
    row.update(extra or {})
    return row


def _tilde(path):
    home = os.path.expanduser("~")
    if os.path.normcase(path).startswith(os.path.normcase(home) + os.sep):
        return "~" + path[len(home):].replace("\\", "/")
    return path.replace("\\", "/")


def cmd_discover(args):
    from .cli import simple_report
    if args.limit <= 0:
        raise UsageError("--limit must be positive")
    rep = simple_report("discover", args.deterministic)
    project = os.path.abspath(args.project_dir)
    notes = []
    cands = []
    home = os.path.expanduser("~")
    if args.provider == "claude-code":
        base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(home, ".claude")
        root = args.store_root or os.path.join(base, "projects")
        _check_root(root, args)
        folder = None
        if os.path.isdir(root):
            names = {n.lower(): n for n in os.listdir(root)}
            for enc in encode_claude_project(project):
                if enc.lower() in names:
                    folder = os.path.join(root, names[enc.lower()])
                    break
        if folder is None:
            notes.append("no Claude Code project folder matches this project directory")
        else:
            for n in os.listdir(folder):
                full = os.path.join(folder, n)
                if n.endswith(".jsonl") and os.path.isfile(full) and not os.path.islink(full):
                    sub = os.path.join(folder, n[:-6], "subagents")
                    subs = len([x for x in os.listdir(sub) if x.startswith("agent-") and x.endswith(".jsonl")]) \
                        if os.path.isdir(sub) and not os.path.islink(sub) else 0
                    cands.append(_meta_row(full, n, {"subagent_files": subs}))
    elif args.provider == "codex":
        base = os.environ.get("CODEX_HOME") or os.path.join(home, ".codex")
        root = args.store_root or os.path.join(base, "sessions")
        _check_root(root, args)
        found = []
        if os.path.isdir(root):
            for dirpath, dirs, files in os.walk(root):
                depth = os.path.relpath(dirpath, root).count(os.sep)
                dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(dirpath, d))] if depth < 3 else []
                for n in files:
                    if n.startswith("rollout-") and n.endswith(".jsonl"):
                        full = os.path.join(dirpath, n)
                        if not os.path.islink(full):
                            found.append(full)
                if len(found) > 20000:
                    notes.append("stopped after 20,000 rollout files")
                    break
        found.sort(key=lambda p: -os.lstat(p).st_mtime)
        if args.match_cwd:
            notes.append("--match-cwd read only the first line (session_meta.cwd) of up to 500 recent files")
            for full in found[:500]:
                if _codex_cwd(full) == os.path.normcase(os.path.normpath(project)):
                    cands.append(_meta_row(full, os.path.basename(full)))
        else:
            notes.append("Codex stores sessions by date, not by project; without --match-cwd these are the most "
                         "recent sessions of any project")
            cands = [_meta_row(p, os.path.basename(p)) for p in found[: args.limit * 5]]
    else:
        db = args.store_root or os.environ.get("OPENCODE_DB") or os.path.join(home, ".local", "share", "opencode",
                                                                              "opencode.db")
        if credential_reason(db):
            raise BlockedError("refused store path: %s" % credential_reason(db))
        if not os.path.isfile(db):
            notes.append("OpenCode database not found; `opencode debug paths db` prints its location")
        else:
            from .adapters.opencode import list_sessions
            rows = list_sessions(db, directory=project, limit=args.limit)
            for r in rows:
                cands.append({"ref": r["id"], "path": _tilde(db) + "#" + str(r["id"]), "session": r["id"],
                              "is_child": r["is_child"], "created": iso(r["time_created"]),
                              "modified": iso(r["time_updated"])})
    cands.sort(key=lambda c: c.get("modified") or "", reverse=True)
    cands = cands[: args.limit]
    rep["discovery"] = {"provider": args.provider, "project_dir": _tilde(project), "candidates": cands,
                        "notes": notes, "content_read": bool(args.match_cwd and args.provider == "codex"),
                        "usage": "pass a candidate path to analyze (OpenCode: DB path with --session ID)"}
    rep["scope"] = {"command": "discover", "provider": args.provider}
    rep["summary"] = {"candidates": len(cands)}
    return rep, EXIT_OK


def _check_root(root, args):
    if credential_reason(root):
        raise BlockedError("refused store root: %s" % credential_reason(root))
    if os.path.isdir(root) and is_broad_root(root) and not args.allow_broad_root:
        raise BlockedError("refused store root %s: home directories and filesystem roots need --allow-broad-root"
                           % _tilde(root))


def _codex_cwd(path):
    try:
        with open(path, "rb") as fh:
            line = fh.readline(1024 * 1024)
        obj = json.loads(line.decode("utf-8", "replace"))
    except (OSError, ValueError):
        return None
    if isinstance(obj, dict) and obj.get("type") == "session_meta" and isinstance(obj.get("payload"), dict):
        cwd = obj["payload"].get("cwd")
        if isinstance(cwd, str):
            return os.path.normcase(os.path.normpath(cwd))
    return None


COMMANDS = {
    "compare": (cmd_compare, "TokenLens comparison"),
    "simulate": (cmd_simulate, "TokenLens savings simulation"),
    "forecast": (cmd_forecast, "TokenLens forecast"),
    "discover": (cmd_discover, "TokenLens session discovery"),
}
