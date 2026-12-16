"""Claude Code adapter (main transcript plus linked subagents/agent-*.jsonl).

Accounting facts (docs/research/trace-formats.md): one API response is written as several
assistant lines that repeat identical usage; usage is counted once per
(message.id, requestId). input_tokens excludes cache reads and writes.
cache_creation.{ephemeral_5m,ephemeral_1h} is a breakdown of
cache_creation_input_tokens and output_tokens_details.thinking_tokens is a
detail of output_tokens; neither is ever added on top.
"""

import fnmatch
import os

from ..inputs import LineReader, safe_child_file
from ..model import Event, Usage
from ..util import as_count, as_number, parse_iso
from .base import (apply_result, new_tool, set_delegation, set_input, set_target, stamp,
                   text_of_blocks)

ADAPTER_VERSION = "claude-code/1"
PROVIDER = "claude-code"

HANDLED = {"assistant", "user", "system", "attachment", "api-request"}
KNOWN_IGNORED = {"api-request-route", "api-request-blob", "api-request-shape", "data-flow-records",
                 "last-prompt", "custom-title", "bridge-session", "atis-latch", "agent-name",
                 "relocated", "summary", "file-history-snapshot", "queue-operation"}

TOOL_KINDS = {
    "Read": "read", "NotebookRead": "read",
    "Glob": "search", "Grep": "search", "LS": "search",
    "Write": "write", "Edit": "write", "MultiEdit": "write", "NotebookEdit": "write",
    "Bash": "shell", "PowerShell": "shell",
    "BashOutput": "shell_io", "KillShell": "shell_io", "KillBash": "shell_io",
    "WebFetch": "web", "WebSearch": "web",
    "Agent": "delegate", "Task": "delegate",
    "SendMessage": "coordinate",
    "TodoWrite": "meta", "ToolSearch": "meta", "Skill": "meta", "AskUserQuestion": "meta",
    "ExitPlanMode": "meta", "EnterPlanMode": "meta",
}
TURN_END_REASONS = {"end_turn", "stop_sequence", "max_tokens", "refusal"}


def tool_kind(name):
    kind = TOOL_KINDS.get(name)
    if kind:
        return kind
    if isinstance(name, str) and name.startswith("mcp__"):
        return "mcp"
    return "other"


def normalize_usage(u):
    inp = as_count(u.get("input_tokens"))
    cr = as_count(u.get("cache_read_input_tokens"))
    cw = as_count(u.get("cache_creation_input_tokens"))
    w5 = w1 = None
    cc = u.get("cache_creation")
    if isinstance(cc, dict):
        w5 = as_count(cc.get("ephemeral_5m_input_tokens"))
        w1 = as_count(cc.get("ephemeral_1h_input_tokens"))
    if cw is None and (w5 is not None or w1 is not None):
        cw = (w5 or 0) + (w1 or 0)
    out = as_count(u.get("output_tokens"))
    reasoning = None
    det = u.get("output_tokens_details")
    if isinstance(det, dict):
        reasoning = as_count(det.get("thinking_tokens"))
    web = None
    stu = u.get("server_tool_use")
    if isinstance(stu, dict):
        web = as_count(stu.get("web_search_requests"))

    def _s(key):
        v = u.get(key)
        return v[:40] if isinstance(v, str) else None

    return Usage(inp, cr, cw, w5, w1, out, reasoning, "subset_of_output", web,
                 speed=_s("speed"), service_tier=_s("service_tier"), inference_geo=_s("inference_geo"))


def _iterations_sum(iterations):
    tot = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0,
           "cache_creation_input_tokens": 0}
    seen = False
    for it in iterations:
        if not isinstance(it, dict):
            continue
        for k in tot:
            v = as_count(it.get(k))
            if v is not None:
                tot[k] += v
                seen = True
    return tot if seen else None


class _FileState:
    def __init__(self, inp, role, agent_hint):
        self.inp = inp
        self.role = role
        self.agent_hint = agent_hint
        self.last_ts = [None]
        self.max_ts = None
        self.backwards = 0
        self.max_jump = 0.0
        self.missing_ts = 0
        self.turns = {}
        self.turn_ended = set()


def parse(ctx, path, ref, include_subagents=True):
    """Parse a main transcript and its linked subagent files."""
    inp = ctx.new_input("claude-code-jsonl", path, ref)
    session_ids = set()
    _parse_file(ctx, _FileState(inp, "main", None), session_ids)
    if include_subagents:
        stem = os.path.basename(path)
        if stem.lower().endswith(".jsonl"):
            stem = stem[:-6]
        session_dir = os.path.join(os.path.dirname(path), stem)
        sub_dir = os.path.join(session_dir, "subagents")
        if os.path.isdir(sub_dir) and not os.path.islink(sub_dir):
            try:
                names = sorted(os.listdir(sub_dir))
            except OSError:
                names = []
            count = 0
            for name in names:
                if not fnmatch.fnmatch(name, "agent-*.jsonl"):
                    continue
                cand = os.path.join(sub_dir, name)
                ok, reason = safe_child_file(session_dir, cand)
                if not ok:
                    ctx.coverage.skipped.append({"ref": stem + "/subagents/" + name, "reason": reason})
                    ctx.security.add("boundary_refused",
                                     "linked subagent file skipped: %s" % reason, "refused")
                    continue
                count += 1
                if ctx.budget.files + count > ctx.budget.max_files:
                    ctx.budget._hit("max_files (%d) reached; remaining subagent files not read"
                                    % ctx.budget.max_files)
                    break
                sub = ctx.new_input("claude-code-subagent-jsonl", cand,
                                    stem + "/subagents/" + name, provenance="linked-subagent",
                                    role="subagent")
                _parse_file(ctx, _FileState(sub, "subagent", name[6:-6]), session_ids)
                if ctx.budget.stopped():
                    break
    for sid in session_ids:
        s = ctx.sessions.get((PROVIDER, sid))
        if s is not None:
            _link_agents(ctx, s)
    return session_ids


def _parse_file(ctx, st, session_ids):
    inp = st.inp
    reader = LineReader(inp, ctx.budget, ctx.coverage, ctx.warnings)
    seen_uuids = ctx.options.setdefault("_cc_seen_uuids", set())
    default_sid = None
    for lineno, obj in reader:
        t = obj.get("type")
        if not isinstance(t, str):
            ctx.coverage.unknown_types["claude-code:<missing type>"] += 1
            continue
        if t not in HANDLED:
            if t in KNOWN_IGNORED:
                ctx.coverage.ignored_types["claude-code:" + t] += 1
            else:
                ctx.coverage.unknown_types["claude-code:" + t[:60]] += 1
            continue
        uuid = obj.get("uuid") if isinstance(obj.get("uuid"), str) else None
        if uuid:
            if uuid in seen_uuids:
                ctx.coverage.duplicate_lines += 1
                continue
            seen_uuids.add(uuid)
        ctx.coverage.entry_types["claude-code:" + t] += 1
        sid = obj.get("sessionId") if isinstance(obj.get("sessionId"), str) else None
        if sid is None:
            sid = default_sid or os.path.basename(inp.path).rsplit(".", 1)[0]
        default_sid = default_sid or sid
        session_ids.add(sid)
        s = ctx.session(PROVIDER, sid, ADAPTER_VERSION)
        if inp.id not in s.inputs:
            s.inputs.append(inp.id)
        ts = parse_iso(obj.get("timestamp"))
        if ts is None:
            st.missing_ts += 1
        else:
            if st.max_ts is not None and ts < st.max_ts - 5.0:
                st.backwards += 1
                st.max_jump = max(st.max_jump, st.max_ts - ts)
            st.max_ts = ts if st.max_ts is None else max(st.max_ts, ts)
        agent_id, kind = _agent_for(obj, st)
        agent = s.agent(agent_id, kind)
        if kind != "main" and agent.parent_id is None:
            agent.parent_id = "main"
            agent.link_basis = "assumed: parent not linked in trace"
        if st.role == "main" and not s.meta.get("version") and isinstance(obj.get("version"), str):
            s.meta["version"] = obj.get("version")[:40]
        if t == "assistant":
            _assistant(ctx, s, st, obj, lineno, ts, agent_id, uuid)
        elif t == "user":
            _user(ctx, s, st, obj, lineno, ts, agent_id)
        elif t == "system":
            _system(ctx, s, st, obj, lineno, ts, agent_id)
        elif t == "attachment":
            att = obj.get("attachment")
            if isinstance(att, dict) and isinstance(att.get("rereadEntry"), dict):
                s.counters["reread_hints"] += 1
        elif t == "api-request":
            s.counters["api_request_lines"] += 1
        if ts is not None:
            st.last_ts[0] = ts
    if st.backwards:
        ctx.warnings.add("clock_skew", "%s: %d timestamp(s) earlier than preceding lines (largest jump %.0f s); "
                         "events were stable-sorted by timestamp" % (inp.ref, st.backwards, st.max_jump))
    if st.missing_ts:
        ctx.warnings.add("missing_timestamps", "%s: %d line(s) without a usable timestamp; durations exclude them"
                         % (inp.ref, st.missing_ts))
    ctx.budget.files += 1


def _agent_for(obj, st):
    if st.role == "subagent":
        aid = obj.get("agentId") if isinstance(obj.get("agentId"), str) else st.agent_hint
        return (aid or "subagent")[:80], "subagent"
    if obj.get("isSidechain") is True:
        aid = obj.get("agentId") if isinstance(obj.get("agentId"), str) else "sidechain"
        return aid[:80], "subagent"
    return "main", "main"


def _turn(st, agent_id):
    return st.turns.get(agent_id)


def _assistant(ctx, s, st, obj, lineno, ts, agent_id, uuid):
    inp = st.inp
    msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
    model = msg.get("model") if isinstance(msg.get("model"), str) else None
    model = model[:120] if model else None
    if model and model != "<synthetic>":
        s.agent(agent_id).models[model] += 1
    if obj.get("isApiErrorMessage") is True:
        ev = Event("api_error", inp.id, lineno, ts, agent_id, _turn(st, agent_id))
        params = obj.get("apiErrorParams") if isinstance(obj.get("apiErrorParams"), dict) else {}
        rli = params.get("rate_limit_info") if isinstance(params.get("rate_limit_info"), dict) else {}
        status = obj.get("apiErrorStatus")
        ev.info = {
            "status": status if isinstance(status, int) and not isinstance(status, bool) else None,
            "error_type": obj.get("apiErrorType")[:60] if isinstance(obj.get("apiErrorType"), str) else None,
            "rate_limit_status": rli.get("status")[:40] if isinstance(rli.get("status"), str) else None,
            "rate_limit_type": rli.get("rateLimitType")[:40] if isinstance(rli.get("rateLimitType"), str) else None,
        }
        stamp(ctx, ev, ts, st.last_ts)
        s.add_event(ev)
    usage = msg.get("usage")
    mid = msg.get("id") if isinstance(msg.get("id"), str) else None
    rid = obj.get("requestId") if isinstance(obj.get("requestId"), str) else None
    if isinstance(usage, dict):
        u = normalize_usage(usage)
        if model == "<synthetic>" and u.is_zero():
            s.counters["synthetic_zero_usage_lines"] += 1
        else:
            if mid and rid:
                key = ("cc", mid, rid)
            elif mid:
                key = ("cc-m", mid)
                s.counters["dedupe_key_message_id_only"] += 1
            elif rid:
                key = ("cc-r", rid)
                s.counters["dedupe_key_request_id_only"] += 1
            else:
                key = ("cc-u", uuid or "%s:%d" % (inp.id, lineno))
                s.counters["dedupe_key_fallback_uuid"] += 1
            ev = Event("request", inp.id, lineno, ts, agent_id, _turn(st, agent_id))
            ev.model = model
            ev.usage = u
            ev.method = "message_usage"
            ev.dedupe_key = key
            cost = as_number(obj.get("costUSD"))
            if cost is not None and cost >= 0:
                ev.recorded_cost = cost
            stamp(ctx, ev, ts, st.last_ts)
            stored = s.add_usage(ev, policy="max")
            if stored is not None:
                if isinstance(usage.get("iterations"), list):
                    tot = _iterations_sum(usage["iterations"])
                    if tot is not None:
                        s.counters["iterations_checked"] += 1
                        top = (u.input_uncached or 0, u.output_total or 0, u.cache_read or 0, u.cache_write or 0)
                        it = (tot["input_tokens"], tot["output_tokens"], tot["cache_read_input_tokens"],
                              tot["cache_creation_input_tokens"])
                        if top != it:
                            s.counters["iterations_mismatch"] += 1
                if u.cache_write is not None and (u.cache_write_5m is not None or u.cache_write_1h is not None):
                    if (u.cache_write_5m or 0) + (u.cache_write_1h or 0) != u.cache_write:
                        s.counters["cache_breakdown_mismatch"] += 1
    content = msg.get("content")
    if isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                continue
            bt = block.get("type")
            if bt == "tool_use":
                _tool_use(ctx, s, st, block, lineno, ts, agent_id)
            elif bt == "text" and ctx.content_analysis:
                ctx.observe_text(block.get("text"), "%s:L%d" % (inp.id, lineno), "assistant text")
    stop = msg.get("stop_reason")
    if stop in TURN_END_REASONS and obj.get("isApiErrorMessage") is not True and model != "<synthetic>":
        tkey = mid or ("%s:%d" % (inp.id, lineno))
        if tkey not in st.turn_ended:
            st.turn_ended.add(tkey)
            ev = Event("turn_end", inp.id, lineno, ts, agent_id, _turn(st, agent_id))
            ev.info = {"stop_reason": stop}
            stamp(ctx, ev, ts, st.last_ts)
            s.add_event(ev)


def _tool_use(ctx, s, st, block, lineno, ts, agent_id):
    name = block.get("name") if isinstance(block.get("name"), str) else "unknown"
    call_id = block.get("id") if isinstance(block.get("id"), str) else None
    tc = new_tool(name, call_id, tool_kind(name))
    inp_obj = block.get("input") if isinstance(block.get("input"), dict) else {}
    set_input(ctx, tc, inp_obj)
    kind = tc.kind
    if kind == "read":
        set_target(ctx, tc, inp_obj.get("file_path") or inp_obj.get("notebook_path") or inp_obj.get("path"))
        rng = (inp_obj.get("offset"), inp_obj.get("limit"), inp_obj.get("pages"))
        tc.full_read = all(v is None for v in rng)
        tc.range_key = None if tc.full_read else repr(rng)
    elif kind == "write":
        target = inp_obj.get("file_path") or inp_obj.get("notebook_path")
        set_target(ctx, tc, target)
        tc.targets_written = [tc.target_digest] if tc.target_digest else None
    elif kind == "search":
        set_target(ctx, tc, inp_obj.get("path"))
    elif kind == "delegate":
        set_delegation(ctx, tc, inp_obj.get("prompt"), inp_obj.get("subagent_type"))
    ev = Event("tool_call", st.inp.id, lineno, ts, agent_id, _turn(st, agent_id))
    ev.tool = tc
    stamp(ctx, ev, ts, st.last_ts)
    s.add_event(ev)
    if call_id:
        if call_id in s.tool_index:
            s.counters["duplicate_tool_call_ids"] += 1
        else:
            s.tool_index[call_id] = tc
    if ctx.content_analysis and kind == "delegate":
        ctx.observe_text(tc.text_sample, ev.ref(), "delegation prompt")


def _user(ctx, s, st, obj, lineno, ts, agent_id):
    inp = st.inp
    msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
    content = msg.get("content")
    results = []
    if isinstance(content, list):
        results = [b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"]
    if results:
        tur = obj.get("toolUseResult") if isinstance(obj.get("toolUseResult"), dict) else None
        for b in results:
            call_id = b.get("tool_use_id") if isinstance(b.get("tool_use_id"), str) else None
            text, items = text_of_blocks(b.get("content"))
            is_error = b.get("is_error") is True
            tc = s.tool_index.get(call_id) if call_id else None
            if tc is None:
                s.counters["orphan_tool_results"] += 1
            else:
                apply_result(ctx, tc, text, items, is_error, ts, inp.id, lineno)
                if tc.kind == "delegate" and tur is not None and len(results) == 1:
                    aid = None
                    for k in ("agentId", "resumedAgentId", "revivedAgentId"):
                        if isinstance(tur.get(k), str):
                            aid = tur[k][:80]
                            break
                    if aid:
                        tc.delegate_agent = aid
                        child = s.agent(aid, "subagent")
                        child.parent_id = agent_id
                        child.delegated_by = call_id
                        child.link_basis = "toolUseResult.agentId"
                        if tc.subagent_type:
                            child.label = tc.subagent_type
            if ctx.content_analysis:
                ctx.observe_text(text, "%s:L%d" % (inp.id, lineno), "tool result")
        return
    text, _items = text_of_blocks(content)
    if obj.get("isCompactSummary") is True:
        s.counters["compact_summaries"] += 1
        return
    if obj.get("isMeta") is True:
        s.counters["meta_user_lines"] += 1
        return
    st.turns[agent_id] = "t%d" % (int((st.turns.get(agent_id) or "t0")[1:]) + 1)
    ev = Event("prompt", inp.id, lineno, ts, agent_id, st.turns[agent_id])
    ev.info = {"chars": len(text)}
    stamp(ctx, ev, ts, st.last_ts)
    s.add_event(ev)
    if ctx.content_analysis:
        ctx.observe_text(text, ev.ref(), "user or task message")


def _system(ctx, s, st, obj, lineno, ts, agent_id):
    sub = obj.get("subtype")
    if sub == "compact_boundary":
        meta = obj.get("compactMetadata") if isinstance(obj.get("compactMetadata"), dict) else {}
        ev = Event("compaction", st.inp.id, lineno, ts, agent_id, _turn(st, agent_id))
        ev.info = {"trigger": meta.get("trigger")[:20] if isinstance(meta.get("trigger"), str) else None,
                   "pre_tokens": as_count(meta.get("preTokens"))}
        stamp(ctx, ev, ts, st.last_ts)
        s.add_event(ev)
    elif isinstance(sub, str) and "error" in sub:
        ev = Event("api_error", st.inp.id, lineno, ts, agent_id, _turn(st, agent_id))
        attempt = as_count(obj.get("retryAttempt"))
        ev.info = {"status": None, "error_type": sub[:40], "retry_attempt": attempt,
                   "rate_limit_status": None, "rate_limit_type": None}
        stamp(ctx, ev, ts, st.last_ts)
        s.add_event(ev)
        if attempt:
            r = Event("retry", st.inp.id, lineno, ts, agent_id, _turn(st, agent_id))
            r.info = {"attempt": attempt}
            stamp(ctx, r, ts, st.last_ts)
            s.add_event(r)
    elif isinstance(sub, str):
        s.counters["system_" + sub[:40]] += 1


def _link_agents(ctx, s):
    for a in s.agents.values():
        if a.kind != "main" and a.parent_id is None:
            a.parent_id = "main"
            a.link_basis = "assumed: parent not linked in trace"
    s.meta["api_request_lines"] = s.counters.get("api_request_lines", 0)
