"""Deterministic measurements over normalized sessions.

Accounting rules live in references/accounting.md. Durations never sum
parallel agent time into wall clock: wall clock is measured on the merged
timeline, and summed agent time is reported separately and labelled.
"""

import collections

from .model import USAGE_FIELDS
from .util import approx_tokens_from_chars, describe, iso, ratio, round_or_none

USAGE_KINDS = ("request", "usage_increment")


class Tally:
    def __init__(self):
        self.records = 0
        self.values = dict.fromkeys(USAGE_FIELDS)
        self.unknown = collections.Counter()
        self.reasoning_separate = 0
        self.relations = collections.Counter()

    def add(self, u):
        self.records += 1
        for f in USAGE_FIELDS:
            v = getattr(u, f)
            if v is None:
                if f not in ("cache_write_5m", "cache_write_1h"):
                    self.unknown[f] += 1
            else:
                self.values[f] = (self.values[f] or 0) + v
        self.relations[u.reasoning_relation] += 1
        if u.reasoning_relation == "separate" and u.reasoning:
            self.reasoning_separate += u.reasoning

    def prompt_total(self):
        vals = [self.values[f] for f in ("input_uncached", "cache_read", "cache_write")]
        if all(v is None for v in vals):
            return None
        return sum(v or 0 for v in vals)

    def output_billable(self):
        out = self.values["output_total"]
        if out is None and not self.reasoning_separate:
            return None
        return (out or 0) + self.reasoning_separate

    def processed_total(self):
        p, o = self.prompt_total(), self.output_billable()
        if p is None and o is None:
            return None
        return (p or 0) + (o or 0)

    def to_dict(self):
        rel = "unknown"
        if len(self.relations) == 1:
            rel = next(iter(self.relations))
        elif len(self.relations) > 1:
            rel = "mixed"
        d = {"records": self.records}
        d.update(self.values)
        d.update({
            "reasoning_relation": rel,
            "prompt_total": self.prompt_total(),
            "output_billable": self.output_billable(),
            "processed_total": self.processed_total(),
            "unknown_fields": {k: v for k, v in sorted(self.unknown.items()) if v},
        })
        return d


def usage_events(sessions):
    for s in sessions:
        for ev in s.events:
            if ev.kind in USAGE_KINDS and ev.usage is not None:
                yield s, ev


def accounting(sessions):
    total = Tally()
    by_model = collections.defaultdict(Tally)
    by_agent = collections.defaultdict(Tally)
    by_turn = collections.defaultdict(Tally)
    by_session = collections.defaultdict(Tally)
    for s, ev in usage_events(sessions):
        u = ev.usage
        total.add(u)
        by_model[ev.model or "unknown"].add(u)
        by_agent[(s.id, ev.agent_id)].add(u)
        by_session[s.id].add(u)
        if ev.turn_id:
            by_turn[(s.id, ev.agent_id, ev.turn_id)].add(u)
    out = {
        "totals": total.to_dict(),
        "by_model": [dict(model=m, **t.to_dict()) for m, t in sorted(by_model.items(), key=lambda kv: -(kv[1].processed_total() or 0))],
        "by_agent": [],
        "by_turn": {"count": len(by_turn), "top": []},
        "by_session": [dict(session=k, **t.to_dict()) for k, t in sorted(by_session.items())],
    }
    agents = {(s.id, a.id): (s, a) for s in sessions for a in s.agents.values()}
    for key, t in sorted(by_agent.items(), key=lambda kv: -(kv[1].processed_total() or 0)):
        s, a = agents.get(key, (None, None))
        out["by_agent"].append(dict(session=key[0], agent=key[1], kind=a.kind if a else None,
                                    parent=a.parent_id if a else None, label=a.label if a else None,
                                    **t.to_dict()))
    turns = sorted(by_turn.items(), key=lambda kv: -(kv[1].processed_total() or 0))
    for key, t in turns[:20]:
        out["by_turn"]["top"].append(dict(session=key[0], agent=key[1], turn=key[2], **t.to_dict()))
    if turns:
        vals = [t.processed_total() or 0 for _, t in turns]
        out["by_turn"]["processed_total_stats"] = describe(vals)
    return out, total


def dedupe_summary(sessions):
    out = []
    for s in sessions:
        d = dict(s.dedupe)
        lines = {k: v for k, v in s.counters.items() if k.startswith("dedupe_key_")}
        out.append({
            "session": s.id,
            "provider": s.provider,
            "method": s.method or ("message_usage" if s.provider == "claude-code" else None),
            "unique_usage_records": d.get("unique_records", 0),
            "duplicate_usage_records": d.get("duplicate_records", 0),
            "duplicates_same_input": d.get("duplicates_same_input", 0),
            "duplicates_across_inputs": d.get("duplicates_across_inputs", 0),
            "conflicting_duplicates": d.get("conflicting_duplicates", 0),
            "dedupe_key_fallbacks": lines,
            "cross_checks": s.cross_checks,
            "counters": {k: v for k, v in sorted(s.counters.items()) if not k.startswith("dedupe_key_")},
            "meta": {k: v for k, v in sorted(s.meta.items()) if k != "session_meta_seen"},
        })
    return out


# ------------------------------------------------------------------ tools

def tool_stats(sessions):
    by_name = {}
    calls = errors = with_result = unknown_status = retries = 0
    for s in sessions:
        last_failed = set()
        for ev in s.events:
            if ev.kind != "tool_call" or ev.tool is None:
                continue
            tc = ev.tool
            calls += 1
            st = by_name.get(tc.name)
            if st is None:
                st = by_name[tc.name] = {"tool": tc.name, "kind": tc.kind, "calls": 0, "errors": 0,
                                         "with_result": 0, "retries": 0, "result_chars": 0,
                                         "max_result_chars": 0, "input_chars": 0}
            st["calls"] += 1
            st["input_chars"] += tc.input_chars or 0
            key = (ev.agent_id, tc.name, tc.input_digest)
            if key in last_failed:
                retries += 1
                st["retries"] += 1
            if tc.has_result:
                with_result += 1
                st["with_result"] += 1
                st["result_chars"] += tc.result_chars or 0
                st["max_result_chars"] = max(st["max_result_chars"], tc.result_chars or 0)
                if tc.is_error is True:
                    errors += 1
                    st["errors"] += 1
                    last_failed.add(key)
                else:
                    last_failed.discard(key)
                    if tc.is_error is None:
                        unknown_status += 1
    rows = []
    for st in sorted(by_name.values(), key=lambda r: (-r["calls"], r["tool"])):
        st["error_rate"] = ratio(st["errors"], st["with_result"])
        st["retry_rate"] = ratio(st["retries"], st["calls"])
        st["result_tokens_approx"] = approx_tokens_from_chars(st["result_chars"])
        rows.append(st)
    return {
        "calls": calls,
        "with_result": with_result,
        "errors": errors,
        "error_status_unknown": unknown_status,
        "error_rate": ratio(errors, with_result),
        "retries": retries,
        "retry_rate": ratio(retries, calls),
        "retry_definition": "a call identical (same agent, tool and input fingerprint) to an earlier call whose result was an error",
        "by_tool": rows,
    }


def api_stats(sessions):
    errors = collections.Counter()
    rate_limited = 0
    retries = 0
    requests = 0
    for s in sessions:
        for ev in s.events:
            if ev.kind == "api_error":
                info = ev.info or {}
                errors[str(info.get("status") or info.get("error_type") or "unknown")] += 1
                if info.get("rate_limit_status") == "rejected" or info.get("status") == 429:
                    rate_limited += 1
            elif ev.kind == "retry":
                retries += 1
            elif ev.kind == "request":
                requests += 1
    meta = {}
    for s in sessions:
        for k in ("rate_limit_primary_max_used_percent", "rate_limit_secondary_max_used_percent"):
            if k in s.meta:
                meta[k] = max(meta.get(k, 0), s.meta[k])
    return {
        "api_errors": sum(errors.values()),
        "api_errors_by_status": dict(sorted(errors.items())),
        "rate_limit_rejections": rate_limited,
        "retries_observed": retries,
        "retry_rate": ratio(retries, requests),
        "rate_limit_snapshots": meta,
        "note": "Observed values only. TokenLens does not forecast rate-limit resets or subscription limits.",
    }


# --------------------------------------------------------------- durations

def _event_times(ev):
    ts = []
    if ev.ts is not None:
        ts.append(ev.ts)
    if ev.tool is not None and ev.tool.result_ts is not None:
        ts.append(ev.tool.result_ts)
    if ev.info and isinstance(ev.info, dict) and ev.info.get("completed"):
        ts.append(ev.info["completed"])
    return ts


def _active(times, threshold):
    times = sorted(times)
    active = 0.0
    gaps = []
    for a, b in zip(times, times[1:]):
        g = b - a
        if g <= threshold:
            active += g
        else:
            gaps.append((a, b))
    return active, gaps


def _tool_wait(gaps, intervals):
    """Total length of idle gaps during which a tool call was pending (call issued, no result yet)."""
    total = 0.0
    for a, b in gaps:
        if any(ta <= a and tb >= b for ta, tb in intervals):
            total += b - a
    return total


def durations(sessions, idle_gap):
    per_session = []
    per_agent = []
    all_times = []
    all_intervals = []
    agent_time_sum = 0.0
    for s in sessions:
        times = []
        agent_times = collections.defaultdict(list)
        tool_intervals = []
        for ev in s.events:
            ts = _event_times(ev)
            times.extend(ts)
            agent_times[ev.agent_id].extend(ts)
            if ev.tool is not None and ev.ts is not None:
                end = ev.tool.result_ts
                tool_intervals.append((ev.ts, end if end is not None else float("inf")))
        all_times.extend(times)
        all_intervals.extend(tool_intervals)
        if not times:
            per_session.append({"session": s.id, "wall_clock_s": None, "active_s": None,
                                "note": "no timestamps"})
            continue
        active, gaps = _active(times, idle_gap)
        tool_intervals.sort()
        longest = sorted(gaps, key=lambda g: -(g[1] - g[0]))[:10]
        gap_rows = []
        for a, b in longest:
            waiting = any(ta <= a and tb >= b for ta, tb in tool_intervals)
            gap_rows.append({"start": iso(a), "seconds": round(b - a, 3),
                             "classification": "tool_call_pending" if waiting else "between_events",
                             "basis": "derived"})
        spans = {}
        for aid, ts in agent_times.items():
            if not ts:
                continue
            a_active, _ = _active(ts, idle_gap)
            span = max(ts) - min(ts)
            spans[aid] = (min(ts), max(ts))
            agent_time_sum += a_active
            ag = s.agents.get(aid)
            per_agent.append({"session": s.id, "agent": aid, "kind": ag.kind if ag else None,
                              "start": iso(min(ts)), "end": iso(max(ts)),
                              "span_s": round(span, 3), "active_s": round(a_active, 3)})
        waits = _tool_wait(gaps, tool_intervals)
        per_session.append({
            "session": s.id,
            "start": iso(min(times)),
            "end": iso(max(times)),
            "wall_clock_s": round(max(times) - min(times), 3),
            "active_s": round(active, 3),
            "tool_wait_s": round(waits, 3),
            "active_including_tool_waits_s": round(active + waits, 3),
            "idle_gaps": {"count": len(gaps), "total_s": round(sum(b - a for a, b in gaps), 3),
                          "longest": gap_rows},
            "critical_path": critical_path(s, spans),
        })
    overall = {}
    if all_times:
        active, gaps = _active(all_times, idle_gap)
        waits = _tool_wait(gaps, all_intervals)
        overall = {"wall_clock_s": round(max(all_times) - min(all_times), 3),
                   "active_s": round(active, 3),
                   "tool_wait_s": round(waits, 3),
                   "active_including_tool_waits_s": round(active + waits, 3),
                   "idle_gaps_excluded": len(gaps),
                   "idle_gap_s_excluded": round(sum(b - a for a, b in gaps), 3)}
    return {
        "idle_gap_threshold_s": idle_gap,
        "overall": overall,
        "agent_active_time_sum_s": round(agent_time_sum, 3),
        "agent_active_time_sum_note": "Sum of per-agent active time. Agents can run in parallel, so this is "
                                      "agent-time, not wall clock.",
        "per_session": per_session,
        "per_agent": sorted(per_agent, key=lambda r: (r["session"], r["start"] or "", r["agent"])),
    }


def critical_path(s, spans):
    """Critical path through the delegation tree from observed agent spans.

    The main agent's span bounds the session. Children of the same parent
    whose spans overlap form a parallel group; within a group the child that
    ends last is critical and the others have slack.
    """
    roots = [aid for aid, a in s.agents.items() if aid in spans and not a.parent_id]
    if not roots:
        return None
    root = "main" if "main" in roots else max(roots, key=lambda k: (spans[k][1] - spans[k][0], k))
    children = collections.defaultdict(list)
    for aid, a in s.agents.items():
        if aid != root and aid in spans and (a.parent_id or aid not in roots):
            children[a.parent_id or root].append(aid)
    groups_out = []
    chain = [root]

    def groups_for(parent):
        kids = sorted(children.get(parent, []), key=lambda k: spans[k][0])
        groups = []
        for k in kids:
            if groups and spans[k][0] < groups[-1]["end"]:
                groups[-1]["agents"].append(k)
                groups[-1]["end"] = max(groups[-1]["end"], spans[k][1])
            else:
                groups.append({"agents": [k], "start": spans[k][0], "end": spans[k][1]})
        return groups

    cur = root
    depth = 0
    while depth < 20:
        groups = groups_for(cur)
        if not groups:
            break
        best = None
        for g in groups:
            durs = {k: spans[k][1] - spans[k][0] for k in g["agents"]}
            crit = max(g["agents"], key=lambda k: (spans[k][1], k))
            wall = g["end"] - g["start"]
            groups_out.append({
                "parent": cur,
                "agents": g["agents"],
                "parallel": len(g["agents"]) > 1,
                "wall_s": round(wall, 3),
                "sum_of_spans_s": round(sum(durs.values()), 3),
                "critical_agent": crit,
                "slack_s": {k: round(g["end"] - spans[k][1], 3) for k in g["agents"] if k != crit},
            })
            if best is None or wall > best[1]:
                best = (crit, wall)
        cur = best[0]
        chain.append(cur)
        depth += 1
    main_span = spans[root][1] - spans[root][0]
    sum_parallel = sum(g["sum_of_spans_s"] - g["wall_s"] for g in groups_out if g["parallel"])
    return {
        "main_span_s": round(main_span, 3),
        "chain": chain,
        "groups": groups_out,
        "overlap_saved_s": round(sum_parallel, 3),
        "basis": "derived from observed first and last event times per agent",
    }


# ------------------------------------------------------- cache and context

def _requests_by_agent(s):
    seqs = collections.defaultdict(list)
    for ev in s.events:
        if ev.kind == "request" and ev.usage is not None:
            seqs[ev.agent_id].append(ev)
        elif ev.kind == "compaction":
            seqs[ev.agent_id].append(ev)
    return seqs


def cache_and_context(sessions, total):
    t = total
    prompt = t.prompt_total()
    cache = {
        "read_share_of_prompt": ratio(t.values["cache_read"], prompt),
        "uncached_share_of_prompt": ratio(t.values["input_uncached"], prompt),
        "write_share_of_prompt": ratio(t.values["cache_write"], prompt),
        "reads_per_written_token": ratio(t.values["cache_read"], t.values["cache_write"]),
        "cache_write_reported": t.values["cache_write"] is not None,
        "likely_expiries": [],
        "notes": [],
    }
    if t.values["cache_write"] is None:
        cache["notes"].append("cache writes not reported by the provider for these records; write-related "
                              "metrics are unknown, not zero")
    context = {"per_agent": [], "compactions": [], "window": None}
    for s in sessions:
        ttl = 300.0
        if s.provider in ("codex",):
            ttl = 600.0
        if any(ev.usage and (ev.usage.cache_write_1h or 0) > 0 for ev in s.events if ev.kind == "request"):
            ttl = 3600.0
        win = s.meta.get("model_context_window")
        for aid, seq in _requests_by_agent(s).items():
            prompts = []
            prev = None
            pending_compaction = None
            for ev in seq:
                if ev.kind == "compaction":
                    pending_compaction = (ev, prev)
                    continue
                u = ev.usage
                p = u.prompt_total()
                if p is not None:
                    prompts.append(p)
                if pending_compaction is not None:
                    cev, before = pending_compaction
                    context["compactions"].append({
                        "session": s.id, "agent": aid, "event": cev.ref(),
                        "trigger": (cev.info or {}).get("trigger"),
                        "pre_tokens_reported": (cev.info or {}).get("pre_tokens"),
                        "prompt_before": before.usage.prompt_total() if before is not None else None,
                        "prompt_after": p,
                    })
                    pending_compaction = None
                if prev is not None and ev.ts is not None and prev.ts is not None:
                    gap = ev.ts - prev.ts
                    pu = prev.usage
                    pp = pu.prompt_total() or 0
                    if gap > ttl and pp > 0:
                        cr = u.cache_read or 0
                        cw = u.cache_write
                        rebuilt = None
                        if cw is not None and cw >= 1024 and cr < 0.5 * pp:
                            rebuilt = cw
                        elif cw is None and (u.input_uncached or 0) >= 1024 and cr < 0.5 * (pu.cache_read or 0):
                            rebuilt = u.input_uncached
                        if rebuilt:
                            cache["likely_expiries"].append({
                                "session": s.id, "agent": aid, "event": ev.ref(), "previous_event": prev.ref(),
                                "gap_s": round(gap, 1), "ttl_assumed_s": ttl, "rebuilt_tokens": rebuilt,
                                "model": ev.model, "basis": "inferred", "method": "heuristic",
                            })
                prev = ev
            if prompts:
                n = len(prompts)
                growth = (prompts[-1] - prompts[0]) / (n - 1) if n > 1 else 0
                context["per_agent"].append({
                    "session": s.id, "agent": aid, "requests": n,
                    "prompt_tokens": describe(prompts),
                    "first": prompts[0], "last": prompts[-1],
                    "mean_growth_per_request": round(growth, 1),
                    "max_share_of_window": ratio(max(prompts), win) if win else None,
                })
        if win:
            context["window"] = max(context["window"] or 0, win)
    if any(s.provider == "codex" and s.method == "cumulative_total_token_usage" for s in sessions):
        context["note"] = ("context sizes per request are not available from cumulative-only Codex traces; "
                           "usage increments are not requests")
    cache["likely_expiry_count"] = len(cache["likely_expiries"])
    cache["likely_expiry_rebuilt_tokens"] = sum(x["rebuilt_tokens"] for x in cache["likely_expiries"])
    cache["likely_expiries"] = cache["likely_expiries"][:25]
    return cache, context


# ------------------------------------------------------------ coordination

def coordination(sessions, fp):
    subagents = []
    totals = {"delegations": 0, "delegation_prompt_chars": 0, "handoff_chars": 0,
              "startup_cache_write_tokens": 0, "startup_prompt_tokens": 0, "subagent_processed_tokens": 0}
    for s in sessions:
        first_req = {}
        agent_tok = collections.Counter()
        for ev in s.events:
            if ev.kind == "request" and ev.usage is not None:
                first_req.setdefault(ev.agent_id, ev)
                agent_tok[ev.agent_id] += ev.usage.processed_total() or 0
        calls = {}
        for ev in s.events:
            if ev.kind == "tool_call" and ev.tool is not None and ev.tool.kind == "delegate":
                totals["delegations"] += 1
                totals["delegation_prompt_chars"] += ev.tool.prompt_chars or 0
                totals["handoff_chars"] += ev.tool.result_chars or 0
                if ev.tool.call_id:
                    calls[ev.tool.call_id] = ev
        for aid, a in sorted(s.agents.items()):
            if a.kind == "main":
                continue
            fr = first_req.get(aid)
            call = calls.get(a.delegated_by) if a.delegated_by else None
            startup_write = fr.usage.cache_write if fr is not None else None
            startup_prompt = fr.usage.prompt_total() if fr is not None else None
            totals["startup_cache_write_tokens"] += startup_write or 0
            totals["startup_prompt_tokens"] += startup_prompt or 0
            totals["subagent_processed_tokens"] += agent_tok.get(aid, 0)
            subagents.append({
                "session": s.id, "agent": aid, "kind": a.kind, "parent": a.parent_id, "label": a.label,
                "link_basis": a.link_basis,
                "models": sorted(a.models),
                "processed_tokens": agent_tok.get(aid, 0),
                "startup_prompt_tokens": startup_prompt,
                "startup_cache_write_tokens": startup_write,
                "delegation_prompt_chars": call.tool.prompt_chars if call else None,
                "handoff_chars": call.tool.result_chars if call else None,
                "delegation_event": call.ref() if call else None,
                "delegation_prompt_fp": fp.public(call.tool.prompt_digest) if call and call.tool.prompt_digest else None,
            })
    return {"subagents": subagents, "totals": totals}


def session_summaries(sessions):
    out = []
    for s in sessions:
        models = collections.Counter()
        for a in s.agents.values():
            models.update(a.models)
        out.append({
            "id": s.id,
            "provider": s.provider,
            "adapter_version": s.adapter_version,
            "inputs": list(s.inputs),
            "agents": len(s.agents),
            "subagents": sum(1 for a in s.agents.values() if a.kind != "main"),
            "events": len(s.events),
            "models": sorted(models),
            "accounting_method": s.method or ("message_usage" if s.provider == "claude-code" else None),
            "reasoning_relation": s.reasoning_relation if s.provider != "claude-code" else "subset_of_output",
            "compactions": sum(1 for e in s.events if e.kind == "compaction"),
            "turns_completed": sum(1 for e in s.events if e.kind == "turn_end"),
        })
    return out


def requests_after_index(s):
    """For each event seq, the number of later requests in the same agent before its next compaction."""
    counts = {}
    per_agent = collections.defaultdict(list)
    for ev in s.events:
        per_agent[ev.agent_id].append(ev)
    for aid, evs in per_agent.items():
        later = 0
        for ev in reversed(evs):
            if ev.kind == "compaction":
                later = 0
            elif ev.kind == "request":
                later += 1
            counts[ev.seq] = later
    return counts


def round_tokens(v):
    return round_or_none(v, 0)
