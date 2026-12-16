"""Markdown rendering. Untrusted values appear only inside code spans or fenced blocks."""

import re

from .sanitize import safe_label

_MD_SPECIAL = re.compile(r"([\\`*_\[\]<>#|~])")


def _esc(text):
    """Free text that may contain trace-derived values: sanitize and escape Markdown syntax."""
    if text is None:
        return ""
    clean = safe_label(str(text), 600) or ""
    return _MD_SPECIAL.sub(r"\\\1", clean)


def _n(v):
    if v is None:
        return "unknown"
    if isinstance(v, float):
        return "{:,.2f}".format(v)
    if isinstance(v, int):
        return "{:,}".format(v)
    return str(v)


def _tok(t, field):
    """Token total with a note when some records did not report the field."""
    v = t.get(field)
    n = (t.get("unknown_fields") or {}).get(field, 0)
    if v is not None and n:
        return "%s (%d record%s unknown)" % (_n(v), n, "" if n == 1 else "s")
    return _n(v)


def _usd(v):
    return "unknown" if v is None else "${:,.4f}".format(v)


def _pct(v):
    return "unknown" if v is None else "{:.1f}%".format(100.0 * v)


def _secs(v):
    if v is None:
        return "unknown"
    v = float(v)
    if v >= 3600:
        return "%.1f h" % (v / 3600)
    if v >= 60:
        return "%.1f min" % (v / 60)
    return "%.1f s" % v


def _code(v):
    s = safe_label(v, 100)
    return "`%s`" % s.replace("|", "\\|") if s else "-"


def _header(rep, title):
    st = rep["status"]
    lines = ["# %s" % title, ""]
    lines.append("Status: **%s** | Mode: %s | Command: %s | TokenLens %s"
                 % (st["state"], rep["execution"]["mode"], rep["scope"].get("command"), rep["tool"]["version"]))
    if st["reasons"]:
        lines.append("")
        lines.append("Partial because: " + _esc("; ".join(st["reasons"])))
    return lines


def _footer(rep, detail):
    lines = []
    if rep.get("warnings"):
        lines += ["", "## Warnings", ""]
        for w in rep["warnings"][: (50 if detail == "full" else 8)]:
            lines.append("- %s: %s" % (w["code"], _esc(w["message"])))
        if detail != "full" and len(rep["warnings"]) > 8:
            lines.append("- (%d more in the JSON report)" % (len(rep["warnings"]) - 8))
    if rep.get("security_events"):
        lines += ["", "## Security events", ""]
        for e in rep["security_events"]:
            lines.append("- %s (%s): %s" % (e["kind"], e["action"], _esc(e["detail"])))
    cov = rep.get("coverage") or {}
    if cov.get("skipped") or cov.get("unsupported") or cov.get("notes"):
        lines += ["", "## Coverage", ""]
        for s in cov.get("skipped", []):
            lines.append("- skipped %s: %s" % (_code(s.get("ref")), _esc(s.get("reason"))))
        for s in cov.get("unsupported", []):
            lines.append("- unsupported %s: %s" % (_code(s.get("ref")), _esc(s.get("reason"))))
        for n in cov.get("notes", [])[: (30 if detail == "full" else 5)]:
            lines.append("- " + _esc(n))
    if rep.get("next_actions"):
        lines += ["", "## Recommendations (advisory)", ""]
        for a in rep["next_actions"]:
            lines.append("- %s (%s)" % (a["text"], a["rationale"]))
    if rep.get("unresolved_questions"):
        lines += ["", "## Open questions", ""]
        for q in rep["unresolved_questions"]:
            lines.append("- " + _esc(q))
    return lines


def render_analyze(rep, detail="summary"):
    lines = _header(rep, "TokenLens analysis")
    sm = rep["summary"]
    sc = rep["scope"]
    lines.append("")
    lines.append("Sessions: %d (%s) | Content analysis: %s | Idle gap threshold: %s"
                 % (sm["sessions"], ", ".join(sm["providers"]) or "none",
                    "on (sanitized excerpts)" if sc.get("content_analysis") else "off (metadata only)",
                    _secs(sc.get("idle_gap_s"))))
    t = rep["usage"]["totals"]
    lines += ["", "## Tokens", "", "| Category | Tokens |", "|---|---:|"]
    lines.append("| Input, uncached | %s |" % _tok(t, "input_uncached"))
    lines.append("| Cache read | %s |" % _tok(t, "cache_read"))
    lines.append("| Cache write | %s |" % _tok(t, "cache_write"))
    lines.append("| Output | %s |" % _tok(t, "output_total"))
    rel = {"subset_of_output": "included in output", "separate": "additional to output",
           "mixed": "relation differs by provider", "unknown": "relation unknown"}.get(t["reasoning_relation"], "")
    lines.append("| Reasoning (%s) | %s |" % (rel, _tok(t, "reasoning")))
    lines.append("| Total processed | %s |" % _n(t["processed_total"]))
    lines.append("")
    lines.append("Usage records counted: %s (after deduplication)." % _n(t["records"]))
    for acc in rep["accounting"]["sessions"]:
        dup = acc["duplicate_usage_records"]
        lines.append("- %s %s: method `%s`, %s unique records, %s duplicate lines or records ignored."
                     % (acc["provider"], _code(acc["session"]), acc["method"], _n(acc["unique_usage_records"]), _n(dup)))
    cost = rep.get("cost") or {}
    est = cost.get("estimate") or {}
    lines += ["", "## Cost", ""]
    if est:
        why = []
        if est.get("unpriced_models"):
            why.append("some models unpriced")
        if est.get("records_with_unknown_counts"):
            why.append("%d record(s) with unknown token counts" % est["records_with_unknown_counts"])
        if est.get("total_usd_high") is not None:
            why.append("up to %s if combined usage crossed a long-context threshold" % _usd(est["total_usd_high"]))
        flag = "" if est.get("complete") else " (incomplete: %s)" % ("; ".join(why) or "see warnings")
        lines.append("API-equivalent estimate: **%s**%s" % (_usd(est.get("total_usd")), flag))
        for row in est.get("by_model", [])[:8]:
            lines.append("- %s: %s over %s records" % (_code(row["model"]), _usd(row["usd"]), _n(row["records"])))
        for m, n in (est.get("unpriced_models") or {}).items():
            lines.append("- %s: price unknown (%s records)" % (_code(m), _n(n)))
        if est.get("tables"):
            lines.append("- Price tables: " + ", ".join("%s (verified %s)" % (x["ref"], x["retrieved_at"]) for x in est["tables"]))
    rec = cost.get("recorded") or {}
    if rec.get("total_usd") is not None:
        lines.append("Recorded by the agent: %s over %s records." % (_usd(rec["total_usd"]), _n(rec["records_with_cost"])))
    lines.append("")
    lines.append("_%s_" % cost.get("disclaimer", ""))
    d = rep["durations"]
    lines += ["", "## Time", ""]
    lines.append("Wall clock %s, active %s (gaps over %s excluded: %s gaps, %s, of which %s waiting on a "
                 "pending tool call)."
                 % (_secs(d["overall"].get("wall_clock_s")), _secs(d["overall"].get("active_s")),
                    _secs(d["idle_gap_threshold_s"]), _n(d["overall"].get("idle_gaps_excluded")),
                    _secs(d["overall"].get("idle_gap_s_excluded")), _secs(d["overall"].get("tool_wait_s"))))
    lines.append("Agent active time summed across agents: %s (agents can overlap, so this is not wall clock)."
                 % _secs(d["agent_active_time_sum_s"]))
    for ps in d["per_session"]:
        cp = ps.get("critical_path")
        if cp and cp.get("groups"):
            par = [g for g in cp["groups"] if g["parallel"]]
            lines.append("Critical path: %s; %d delegation group(s), %d parallel; overlap saved %s."
                         % (" > ".join(_code(x) for x in cp["chain"]), len(cp["groups"]), len(par),
                            _secs(cp["overlap_saved_s"])))
    tl = rep["tools"]
    lines += ["", "## Tools", ""]
    lines.append("%s calls, error rate %s, retry rate %s." % (_n(tl["calls"]), _pct(tl["error_rate"]), _pct(tl["retry_rate"])))
    rows = tl["by_tool"] if detail == "full" else tl["by_tool"][:8]
    if rows:
        lines += ["", "| Tool | Calls | Errors | Result chars | Max result |", "|---|---:|---:|---:|---:|"]
        for r in rows:
            lines.append("| %s | %s | %s | %s | %s |" % (_code(r["tool"]), _n(r["calls"]), _n(r["errors"]),
                                                       _n(r["result_chars"]), _n(r["max_result_chars"])))
    c = rep["cache"]
    lines += ["", "## Cache and context", ""]
    lines.append("Cache read share of prompt: %s; reads per written token: %s; likely cache expiries after idle "
                 "gaps: %s (inferred, %s tokens re-written)." % (_pct(c["read_share_of_prompt"]),
                                                                 _n(c["reads_per_written_token"]),
                                                                 _n(c["likely_expiry_count"]),
                                                                 _n(c["likely_expiry_rebuilt_tokens"])))
    for pa in rep["context"]["per_agent"][: (50 if detail == "full" else 3)]:
        pt = pa["prompt_tokens"]
        lines.append("- %s: %s requests, prompt tokens first %s, max %s, mean growth %s per request."
                     % (_code(pa["agent"]), _n(pa["requests"]), _n(pa["first"]), _n(pt["max"]),
                        _n(pa["mean_growth_per_request"])))
    co = rep["coordination"]
    if co["subagents"]:
        tt = co["totals"]
        lines += ["", "## Delegation", ""]
        lines.append("%s delegations; subagent tokens %s; startup cache writes %s; delegation prompts %s chars; "
                     "handoffs %s chars." % (_n(tt["delegations"]), _n(tt["subagent_processed_tokens"]),
                                             _n(tt["startup_cache_write_tokens"]), _n(tt["delegation_prompt_chars"]),
                                             _n(tt["handoff_chars"])))
    oc = rep["outcomes"]
    lines += ["", "## Outcomes", ""]
    lines.append("Observed completed turns: %s; tokens per completed turn: %s." % (_n(oc["observed_completed_turns"]), _n(oc["tokens_per_completed_turn"])))
    if oc.get("ledger"):
        lines.append("Ledger (untrusted, user supplied): %s verified of %s; tokens per verified outcome: %s."
                     % (_n(oc["ledger"]["verified"]), _n(oc["ledger"]["total"]), _n(oc["tokens_per_verified_outcome"])))
    fs = rep["findings"]
    lines += ["", "## Findings", ""]
    if not fs:
        lines.append("No inefficiency patterns detected by the deterministic rules.")
    for f in fs[: (len(fs) if detail == "full" else 10)]:
        lines.append("- [%s] **%s** %s: %s (confidence %s; evidence %s)"
                     % (f["id"], f["severity"], f["category"], _esc(f["title"]), f["confidence"]["level"],
                        ", ".join(f["evidence"][:4]) + (" ..." if len(f["evidence"]) > 4 else "")))
    if detail != "full" and len(fs) > 10:
        lines.append("- (%d more findings in the JSON report or with --detail full)" % (len(fs) - 10))
    if detail == "full":
        ex = [e for e in rep["evidence"] if e.get("excerpt")]
        if ex:
            lines += ["", "## Excerpts (untrusted, sanitized, redacted)", ""]
            for e in ex[:30]:
                lines.append("%s from %s:" % (e["id"], _code(e["source"].get("event"))))
                lines += ["```text", e["excerpt"]["text"], "```"]
    lines += _footer(rep, detail)
    return "\n".join(lines) + "\n"


def render_generic(rep, title, detail="summary"):
    import json
    lines = _header(rep, title)
    body = {k: v for k, v in rep.items() if k in ("summary", "comparison", "simulation", "forecast",
                                                    "discovery", "pricing", "detection", "capabilities")}
    for key, val in body.items():
        if not val:
            continue
        lines += ["", "## %s" % key.capitalize(), "", "```json", json.dumps(val, indent=2, sort_keys=True)[:20000], "```"]
    lines += _footer(rep, detail)
    return "\n".join(lines) + "\n"
