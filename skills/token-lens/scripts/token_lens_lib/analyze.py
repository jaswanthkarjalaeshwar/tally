"""The analyze command: parse traces, measure, detect, price, report."""

import collections
import hashlib
import time

from . import adapters, analysis, findings as findings_mod, outcomes as outcomes_mod, pricing
from .adapters.base import ParseContext
from .errors import EXIT_OK
from .fingerprint import Fingerprinter
from .model import Budget, Coverage, Warnings
from .report import EvidenceRegistry, capabilities, envelope, next_actions
from .security import SecurityLog
from .util import now_ts, ratio

DEFAULT_IDLE_GAP = 300.0


def make_budget(opts):
    return Budget(max_events=opts.get("max_events") or 1000000,
                  max_file_bytes=opts.get("max_file_bytes") or 4 * 1024 ** 3,
                  max_total_bytes=opts.get("max_total_bytes") or 16 * 1024 ** 3,
                  max_line_bytes=opts.get("max_line_bytes") or 64 * 1024 ** 2,
                  max_files=opts.get("max_files") or 1000,
                  timeout_s=opts.get("timeout") or 900.0)


def suspected_cumulative(sessions):
    """Flag incremental usage series whose output counts only ever grow (looks like running totals)."""
    out = []
    for s in sessions:
        series = collections.defaultdict(list)
        for ev in s.events:
            if ev.kind == "request" and ev.usage is not None and ev.usage.output_total is not None:
                series[ev.agent_id].append(ev.usage.output_total)
        for aid, vals in series.items():
            n = len(vals)
            if n < 8:
                continue
            nondecreasing = all(b >= a for a, b in zip(vals, vals[1:]))
            strict = sum(1 for a, b in zip(vals, vals[1:]) if b > a)
            if nondecreasing and strict >= 0.75 * (n - 1) and vals[-1] >= 3 * max(vals[0], 1):
                out.append({"session": s.id, "agent": aid, "records": n})
    return out


def run(opts):
    """Analyze traces. Returns (report dict, exit code, context) for reuse by other commands."""
    t0 = time.monotonic()
    started = now_ts()
    budget = make_budget(opts)
    cov, warns, sec = Coverage(), Warnings(), SecurityLog()
    fp = Fingerprinter(opts.get("fingerprint_salt"))
    options = {"content_analysis": bool(opts.get("content_analysis")), "show_paths": bool(opts.get("show_paths"))}
    ctx = ParseContext(options, budget, cov, warns, sec, fp)
    idle_gap = float(opts.get("idle_gap") or DEFAULT_IDLE_GAP)
    adapters.load(ctx, opts["paths"], provider=opts.get("provider") or "auto",
                  session_id=opts.get("session"), include_subagents=not opts.get("no_subagents"),
                  mapping=opts.get("mapping"), preset=opts.get("preset"))
    if opts.get("deterministic") and fp.salt_source == "random":
        h = hashlib.sha256(b"token-lens-derived-salt")
        for inp in ctx.inputs:
            if inp.content_key:
                h.update(inp.content_key)
        fp.set_derived_salt(h.digest())
    sessions = sorted(ctx.sessions.values(), key=lambda s: (s.provider, s.id))
    acct, total = analysis.accounting(sessions)
    tools = analysis.tool_stats(sessions)
    api = analysis.api_stats(sessions)
    durs = analysis.durations(sessions, idle_gap)
    cache, context = analysis.cache_and_context(sessions, total)
    coord = analysis.coordination(sessions, fp)
    sink = findings_mod.detect(sessions, fp, opts.get("thresholds"), options["content_analysis"])
    findings_mod.cache_findings(sessions, cache, sink)
    for item in suspected_cumulative(sessions):
        warns.add("suspected_cumulative_usage", "session %s agent %s: output token counts never decrease over %d "
                  "requests, which looks like running totals in a field treated as per-request; totals may be "
                  "overstated" % (item["session"], item["agent"], item["records"]))
    if opts.get("no_pricing"):
        cost = {"currency": "USD", "disclaimer": pricing.DISCLAIMER, "recorded": None,
                "estimate": None, "note": "pricing disabled by --no-pricing"}
    else:
        tables = pricing.load_tables(opts.get("pricing"))
        cost = pricing.estimate(sessions, pricing.PriceBook(tables), warns)
    outcome = None
    if opts.get("outcomes"):
        outcome = outcomes_mod.load(opts["outcomes"])
    completed_turns = sum(1 for s in sessions for e in s.events
                          if e.kind == "turn_end" and (e.info or {}).get("outcome") in (None, "completed", "succeeded"))
    processed = total.processed_total()
    outcomes_section = {
        "observed_completed_turns": completed_turns,
        "tokens_per_completed_turn": round(processed / completed_turns, 1) if processed and completed_turns else None,
        "completed_turn_note": "Completed turns are observed completion events, not verified outcomes.",
        "ledger": outcome,
        "tokens_per_verified_outcome": (round(processed / outcome["verified"], 1)
                                        if outcome and outcome["verified"] and processed else None),
        "cost_per_verified_outcome_usd": (round(cost["estimate"]["total_usd"] / outcome["verified"], 6)
                                          if outcome and outcome["verified"] and cost.get("estimate")
                                          and cost["estimate"].get("total_usd") else None),
    }
    # ---- assemble report
    reasons = []
    if budget.exhausted:
        reasons.extend(budget.exhausted)
    if cov.corrupted_lines:
        reasons.append("%d corrupted line(s) skipped" % cov.corrupted_lines)
    if cov.oversized_lines:
        reasons.append("%d line(s) above --max-line-bytes skipped" % cov.oversized_lines)
    real_skips = [x for x in cov.skipped if not x.get("duplicate")]
    if real_skips:
        reasons.append("%d input(s) skipped" % len(real_skips))
    for s in sessions:
        if s.meta.get("records_incomplete"):
            reasons.append("session %s: per-response usage records cover only part of the usage; totals use "
                           "cumulative counters" % s.id)
    if cov.unsupported:
        reasons.append("%d input(s) unsupported" % len(cov.unsupported))
    state = "partial" if reasons else "complete"
    caps = capabilities()
    limitations = [
        "Token counts come from the trace; hidden provider-side computation is not visible.",
        "Tool result sizes are characters; token figures derived from them are approximate (3 to 4 characters per token).",
    ]
    if not options["content_analysis"]:
        limitations.append("Metadata-only mode: message and tool text was not inspected for reporting; "
                           "near-duplicate detection and instruction scanning need --content-analysis.")
    seed = "|".join([opts.get("command", "analyze")] + [i.sha256 or i.ref for i in ctx.inputs] +
                    [str(opts.get(k)) for k in ("provider", "session", "content_analysis", "idle_gap")])
    scope = {
        "inputs": [i.ref for i in ctx.inputs],
        "provider": opts.get("provider") or "auto",
        "session": opts.get("session"),
        "content_analysis": options["content_analysis"],
        "show_paths": options["show_paths"] or options["content_analysis"],
        "subagents_included": not opts.get("no_subagents"),
        "idle_gap_s": idle_gap,
        "fingerprint_salt": fp.salt_source,
        "pricing_tables": "bundled" if not opts.get("pricing") else "user-supplied",
        "thresholds": dict(findings_mod.DEFAULT_THRESHOLDS, **(opts.get("thresholds") or {})),
    }
    rep = envelope(opts.get("command", "analyze"), opts.get("deterministic"), started, now_ts(),
                   int((time.monotonic() - t0) * 1000), seed, scope, [i.to_dict() for i in ctx.inputs],
                   state, reasons, caps, limitations)
    ev_reg = EvidenceRegistry(ctx.inputs, options["content_analysis"])
    out_findings = []
    for f in sink.items:
        f = dict(f)
        f["evidence"] = [ev_reg.event(e) for e in f.pop("_events")]
        out_findings.append(f)
    for cat, n in sink.truncated.items():
        cov.note("%d additional %s finding(s) not listed (cap %d per category)" % (n, cat, findings_mod.MAX_PER_CATEGORY))
    rep["findings"] = out_findings
    rep["security_events"] = sec.to_list(ev_reg.ref)
    rep["evidence"] = ev_reg.to_list()
    rep["next_actions"] = next_actions(out_findings)
    rep["sessions"] = analysis.session_summaries(sessions)
    rep["accounting"] = {
        "methodology": "references/accounting.md",
        "rules": [
            "Claude Code: usage counted once per (message.id, requestId); input excludes cache reads and writes; "
            "cache_creation breakdown and thinking_tokens are details, never added.",
            "Codex: token_usage_record summed once per response_id when present, else cumulative "
            "total_token_usage deltas with repeats skipped and resets starting new segments; cached input is a "
            "subset of input; reasoning is a subset of output.",
            "OpenCode: per-message tokens; input excludes cache; reasoning is additional to output (verified in "
            "OpenCode source); session_v2 aggregates are cross-checked, not added.",
        ],
        "sessions": analysis.dedupe_summary(sessions),
    }
    rep["usage"] = acct
    rep["tools"] = tools
    rep["api"] = api
    rep["durations"] = durs
    rep["cache"] = cache
    rep["context"] = context
    rep["coordination"] = coord
    rep["cost"] = cost
    rep["outcomes"] = outcomes_section
    sev = collections.Counter(f["severity"] for f in out_findings)
    t = acct["totals"]
    est = (cost.get("estimate") or {}) if cost else {}
    rep["summary"] = {
        "sessions": len(sessions),
        "providers": sorted({s.provider for s in sessions}),
        "usage_records": t["records"],
        "tokens": {k: t[k] for k in ("input_uncached", "cache_read", "cache_write", "output_total", "reasoning",
                                     "reasoning_relation", "prompt_total", "processed_total")},
        "estimated_cost_usd": est.get("total_usd"),
        "estimated_cost_complete": est.get("complete"),
        "recorded_cost_usd": (cost.get("recorded") or {}).get("total_usd") if cost else None,
        "wall_clock_s": durs["overall"].get("wall_clock_s"),
        "active_s": durs["overall"].get("active_s"),
        "tool_calls": tools["calls"],
        "tool_error_rate": tools["error_rate"],
        "cache_read_share": cache["read_share_of_prompt"],
        "findings_by_severity": {k: sev[k] for k in ("critical", "high", "medium", "low", "info") if sev[k]},
        "subscription_note": "Subscription usage is not an API bill; cost figures are API-equivalent estimates.",
    }
    analyzed = [i.ref for i in ctx.inputs if i.status in ("read", "partial")]
    notes = list(cov.notes)
    if cov.unknown_types:
        notes.append("unknown entry types skipped and counted: " + ", ".join(
            "%s (%d)" % (k, v) for k, v in sorted(cov.unknown_types.items())[:30]))
    if cov.duplicate_lines:
        warns.add("duplicate_event_lines", "%d duplicate trace line(s) (same line uuid) were skipped"
                  % cov.duplicate_lines)
    for s in sessions:
        d = s.dedupe
        if s.provider == "codex" and s.counters.get("duplicate_response_records"):
            warns.add("duplicate_usage_record", "session %s: %d duplicate token_usage_record line(s) for an "
                      "already counted response_id were ignored" % (s.id, s.counters["duplicate_response_records"]))
        if d.get("duplicates_across_inputs"):
            warns.add("duplicate_usage_across_inputs", "session %s: %d usage record(s) also present in another "
                      "input (resumed or forked copies) were counted once" % (s.id, d["duplicates_across_inputs"]))
        if d.get("conflicting_duplicates"):
            warns.add("conflicting_duplicate_usage", "session %s: %d duplicate usage record(s) disagreed; the "
                      "%s record was kept" % (s.id, d["conflicting_duplicates"],
                                              "smaller" if s.method == "cumulative_total_token_usage" else "larger"))
        if s.counters.get("dedupe_key_fallback_uuid"):
            warns.add("dedupe_fallback", "session %s: %d usage line(s) lacked message.id and requestId; deduplicated "
                      "by line uuid, which cannot merge repeated lines of one response" % (s.id, s.counters["dedupe_key_fallback_uuid"]))
        if s.counters.get("iterations_mismatch"):
            warns.add("iterations_mismatch", "session %s: %d request(s) whose usage.iterations[] sum differs from the "
                      "top-level usage; top-level values were used" % (s.id, s.counters["iterations_mismatch"]))
        if s.counters.get("cache_write_not_within_input"):
            warns.add("cache_write_semantics", "session %s: cache_write_input_tokens exceeded non-cached input in %d "
                      "record(s); treated as separate (relation unverified)" % (s.id, s.counters["cache_write_not_within_input"]))
        for chk in s.cross_checks:
            pct = chk.get("gap_percent")
            if pct is not None and abs(pct) >= 1.0:
                warns.add("cross_check_gap", "session %s: %s (%s) differs by %s%%; both values are reported in "
                          "accounting" % (s.id, chk["check"], chk["field"], pct))
    rep["coverage"] = {
        "analyzed": analyzed,
        "skipped": cov.skipped,
        "unsupported": cov.unsupported,
        "notes": notes,
        "lines_total": cov.lines_total,
        "records_parsed": cov.records_parsed,
        "corrupted_lines": cov.corrupted_lines,
        "corrupted_refs": cov.corrupted_refs,
        "oversized_lines": cov.oversized_lines,
        "blank_lines": cov.blank_lines,
        "duplicate_lines": cov.duplicate_lines,
        "entry_types": dict(sorted(cov.entry_types.items())),
        "ignored_types": dict(sorted(cov.ignored_types.items())),
        "unknown_types": dict(sorted(cov.unknown_types.items())),
    }
    rep["warnings"] = warns.to_list()
    rep["unresolved_questions"] = _questions(sessions, cost, outcome)
    rep["resources"] = {"elapsed_ms": None if opts.get("deterministic") else int((time.monotonic() - t0) * 1000),
                        "files_read": len(ctx.inputs), "bytes_read": sum(i.bytes for i in ctx.inputs),
                        "events_read": budget.events}
    rep["status"]["state"] = state
    rep["status"]["reasons"] = reasons
    return rep, EXIT_OK, ctx


def _questions(sessions, cost, outcome):
    qs = []
    if outcome is None:
        qs.append("Task quality and completion are not measured from token data; supply an outcome ledger "
                  "(--outcomes) to relate tokens to verified results.")
    est = (cost or {}).get("estimate") or {}
    if est.get("unpriced_models"):
        qs.append("Which price applies to %s? Supply a price table with --pricing to estimate it."
                  % ", ".join(sorted(est["unpriced_models"])))
    if any(a.link_basis and a.link_basis.startswith("assumed") for s in sessions for a in s.agents.values()):
        qs.append("Some subagents could not be linked to the delegating call; their parent was assumed to be "
                  "the main agent.")
    return qs


def headline(rep):
    """Short metrics used by compare and forecast."""
    t = rep["usage"]["totals"]
    est = (rep.get("cost") or {}).get("estimate") or {}
    return {
        "tokens_processed": t["processed_total"],
        "input_uncached": t["input_uncached"],
        "cache_read": t["cache_read"],
        "cache_write": t["cache_write"],
        "output_total": t["output_total"],
        "reasoning": t["reasoning"],
        "requests": t["records"],
        "estimated_cost_usd": est.get("total_usd"),
        "cost_complete": est.get("complete"),
        "wall_clock_s": rep["durations"]["overall"].get("wall_clock_s"),
        "active_s": rep["durations"]["overall"].get("active_s"),
        "tool_calls": rep["tools"]["calls"],
        "tool_error_rate": rep["tools"]["error_rate"],
        "cache_read_share": rep["cache"]["read_share_of_prompt"],
        "findings": len(rep["findings"]),
        "completed_turns": rep["outcomes"]["observed_completed_turns"],
        "verified_outcomes": (rep["outcomes"]["ledger"] or {}).get("verified") if rep["outcomes"].get("ledger") else None,
        "models": sorted({m for s in rep["sessions"] for m in s["models"]}),
        "subagents": sum(s["subagents"] for s in rep["sessions"]),
        "share_output": ratio(t["output_total"], t["processed_total"]),
    }
