"""Codex rollout adapter (~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl).

Accounting (docs/research/trace-formats.md in the repository, codex-rs/protocol):
1. When token_usage_record lines exist ("Best-effort Responses API usage
   observed for one completed response"), usage is summed once per unique
   response_id and cross-checked against the maximum thread_token_usage per
   thread and against the final cumulative token_count total.
2. Otherwise the cumulative token_count.info.total_token_usage is used:
   consecutive identical totals are repeats and skipped; a decrease starts a
   new segment (resume or fork). Usage = sum of positive deltas, which equals
   the sum of segment finals. last_token_usage is only cross-checked.
cached_input_tokens is a subset of input_tokens (verified on 10,266 objects).
cache_write_input_tokens is treated as part of the non-cached input when it
fits (codex-rs non_cached_input = input - cached); UNVERIFIED, so it is
labelled and a warning is raised when it does not fit. total_tokens is the
context-window count in codex-rs, so it is never used for billing.
"""

import json
import os
import re

from ..inputs import LineReader
from ..model import Event, Usage
from ..util import as_count, parse_iso
from .base import (apply_result, classify_shell_search, clean, new_tool, parse_shell_read, patch_targets,
                   set_input, set_target, stamp, text_of_blocks)

ADAPTER_VERSION = "codex/1"
PROVIDER = "codex"
KEYS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens",
        "reasoning_output_tokens")
SHELL_NAMES = {"shell", "container.exec", "exec_command", "local_shell", "unified_exec", "exec",
               "shell_command", "js", "write_stdin"}
_UUID_RE = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$", re.I)
_EXIT_RE = re.compile(r"(?:^|\n)(?:Exit code|Process exited with code)[: ]+(-?\d+)", re.I)
IGNORED_EVENT_MSGS = {"item_completed", "thread_settings_applied", "agent_message", "agent_reasoning",
                      "agent_reasoning_raw_content", "exec_command_begin", "patch_apply_begin",
                      "patch_apply_end", "mcp_tool_call_begin", "mcp_tool_call_end", "web_search_begin",
                      "web_search_end", "background_event", "plan_update", "turn_diff",
                      "get_history_entry_response", "agent_reasoning_section_break",
                      "exec_command_output_delta", "entered_review_mode", "exited_review_mode"}


def usage_from_counts(inp, cached, cache_write, out, reasoning, provider_total, s):
    uncached = None
    if inp is not None:
        cr = cached or 0
        if cr > inp:
            s.counters["cached_exceeds_input"] += 1
            cr = inp
        uncached = inp - cr
        if cache_write is not None and cache_write > 0:
            if cache_write <= uncached:
                uncached -= cache_write
                s.counters["cache_write_within_input"] += 1
            else:
                s.counters["cache_write_not_within_input"] += 1
    return Usage(uncached, cached, cache_write, None, None, out, reasoning, "subset_of_output",
                 provider_total=provider_total)


def _usage_dict(ud, s):
    if not isinstance(ud, dict):
        return None, None
    vals = [as_count(ud.get(k)) for k in KEYS]
    has_cw = "cache_write_input_tokens" in ud
    total = as_count(ud.get("total_tokens"))
    u = usage_from_counts(vals[0], vals[1], vals[2] if has_cw else None, vals[3], vals[4], total, s)
    if total is not None and vals[0] is not None and vals[3] is not None and total != vals[0] + vals[3]:
        s.counters["total_tokens_differs_from_input_plus_output"] += 1
    return u, tuple(v or 0 for v in vals)


def _tool_kind(name):
    if name in SHELL_NAMES:
        return "shell"
    if name == "apply_patch":
        return "write"
    if name in ("update_plan", "request_user_input"):
        return "meta"
    if name == "view_image":
        return "read"
    if name in ("web_search", "web.run", "web_fetch"):
        return "web"
    if "mcp" in name.lower() or "__" in name:
        return "mcp"
    return "other"


# Commands whose exit status 1 means "no match" or "different", not failure.
NO_MATCH_OK = {"rg", "grep", "egrep", "fgrep", "zgrep", "diff", "cmp", "test", "["}


def _exit_is_error(code, command_head=None):
    if command_head in NO_MATCH_OK:
        return code >= 2 or code < 0
    return code != 0


def _error_from_output(output, command_head=None):
    """Best-effort error flag from a tool output (True, False or None for unknown)."""
    if isinstance(output, dict):
        if output.get("success") is False:
            return True
        if output.get("success") is True:
            return False
        output = output.get("content") if isinstance(output.get("content"), str) else None
    if not isinstance(output, str):
        return None
    head = output[:4000]
    if head.lstrip().startswith("{"):
        try:
            obj = json.loads(output if len(output) < 4000000 else "{}")
        except ValueError:
            obj = None
        if isinstance(obj, dict):
            meta = obj.get("metadata")
            if isinstance(meta, dict) and isinstance(meta.get("exit_code"), int):
                return _exit_is_error(meta["exit_code"], command_head)
    m = _EXIT_RE.search(head)
    if m:
        return _exit_is_error(int(m.group(1)), command_head)
    return None


def _command_head(command):
    """First program name of a shell command (unwrapping bash -lc / pwsh -Command)."""
    if isinstance(command, list):
        argv = [a for a in command if isinstance(a, str)]
        if len(argv) >= 3 and argv[0].lower() in ("bash", "sh", "zsh", "pwsh", "powershell") and \
                argv[1] in ("-lc", "-c", "-Command"):
            command = argv[2]
        elif argv:
            return os.path.basename(argv[0]).lower()
        else:
            return None
    if not isinstance(command, str):
        return None
    parts = command.strip().split(None, 1)
    return os.path.basename(parts[0]).lower() if parts else None


class _State:
    def __init__(self, inp):
        self.inp = inp
        self.last_ts = [None]
        self.turn = None
        self.model = None
        self.turn_models = {}
        self.records = 0
        self.pending = []
        self.cum_prev = None
        self.segments = 0
        self.repeats = 0
        self.last_sum = [0, 0, 0, 0, 0]
        self.thread_max = {}
        self.present_prev = None
        self.dips = 0
        self.rec_seen_sum = [0, 0, 0, 0, 0]
        self.seg_sum = [0, 0, 0, 0, 0]
        self.rec_sum = [0, 0, 0, 0, 0]
        self.max_ts = None
        self.backwards = 0
        self.missing_ts = 0


def parse(ctx, path, ref):
    inp = ctx.new_input("codex-rollout-jsonl", path, ref)
    stem = os.path.basename(path).rsplit(".", 1)[0]
    m = _UUID_RE.search(stem)
    sid = m.group(1).lower() if m else stem
    s = ctx.session(PROVIDER, sid, ADAPTER_VERSION)
    s.inputs.append(inp.id)
    s.agent("main", "main")
    st = _State(inp)
    reader = LineReader(inp, ctx.budget, ctx.coverage, ctx.warnings)
    for lineno, obj in reader:
        t = obj.get("type")
        payload = obj.get("payload")
        if not isinstance(t, str) or not isinstance(payload, dict):
            ctx.coverage.unknown_types["codex:%s" % (clean(t, 60) or "<missing type>")] += 1
            continue
        ts = parse_iso(obj.get("timestamp"))
        if ts is None:
            st.missing_ts += 1
        else:
            if st.max_ts is not None and ts < st.max_ts - 5.0:
                st.backwards += 1
            st.max_ts = ts if st.max_ts is None else max(st.max_ts, ts)
        handled = True
        if t == "session_meta":
            _meta(s, payload)
        elif t == "turn_context":
            tid = clean(payload.get("turn_id"), 80)
            model = clean(payload.get("model"))
            if model:
                st.model = model
                s.agent("main").models[st.model] += 1
                if tid:
                    st.turn_models[tid] = st.model
            if tid:
                st.turn = tid
            effort = clean(payload.get("effort"), 20)
            if effort:
                s.meta.setdefault("efforts", {})
                s.meta["efforts"][effort] = s.meta["efforts"].get(effort, 0) + 1
        elif t == "response_item":
            _response_item(ctx, s, st, payload, lineno, ts)
        elif t == "event_msg":
            handled = _event_msg(ctx, s, st, payload, lineno, ts, obj)
        elif t == "token_usage_record":
            _record(ctx, s, st, payload, lineno, ts)
        elif t == "compacted":
            ev = Event("compaction", inp.id, lineno, ts, "main", st.turn)
            ev.info = {"trigger": None, "pre_tokens": None,
                       "window_number": as_count(payload.get("window_number"))}
            stamp(ctx, ev, ts, st.last_ts)
            s.add_event(ev)
        elif t == "world_state":
            ctx.coverage.ignored_types["codex:world_state"] += 1
            handled = None
        else:
            ctx.coverage.unknown_types["codex:" + (clean(t, 60) or "?")] += 1
            handled = None
        if handled:
            ctx.coverage.entry_types["codex:" + t] += 1
        if ts is not None:
            st.last_ts[0] = ts
    _finish(ctx, s, st)
    ctx.budget.files += 1
    return {sid}


def _meta(s, p):
    if s.meta.get("session_meta_seen"):
        s.counters["repeated_session_meta"] += 1
        return
    s.meta["session_meta_seen"] = True
    for key in ("cli_version", "originator", "source"):
        v = clean(p.get(key), 60)
        if v:
            s.meta[key] = v
    if isinstance(p.get("id"), str):
        s.meta["session_meta_id"] = clean(p["id"], 80)
        if p["id"].lower() != s.id:
            s.counters["session_meta_id_differs_from_file_name"] += 1


def _response_item(ctx, s, st, p, lineno, ts):
    pt = p.get("type")
    inp = st.inp
    if pt in ("function_call", "custom_tool_call", "local_shell_call"):
        name = p.get("name") if isinstance(p.get("name"), str) else ("local_shell" if pt == "local_shell_call" else "unknown")
        call_id = p.get("call_id") if isinstance(p.get("call_id"), str) else (p.get("id") if isinstance(p.get("id"), str) else None)
        tc = new_tool(name, call_id, _tool_kind(name))
        raw = p.get("arguments") if pt == "function_call" else p.get("input")
        if pt == "local_shell_call":
            action = p.get("action") if isinstance(p.get("action"), dict) else {}
            raw = {"command": action.get("command")}
        args = raw
        if isinstance(raw, str) and pt == "function_call" and len(raw) < 4000000:
            try:
                args = json.loads(raw)
            except ValueError:
                args = raw
        set_input(ctx, tc, args)
        if tc.kind == "shell":
            command = args.get("command", args.get("cmd")) if isinstance(args, dict) else args
            tc.command_head = _command_head(command)
            read = parse_shell_read(command)
            if read:
                tc.kind = "read"
                set_target(ctx, tc, read[0])
                tc.range_key = read[1]
                tc.full_read = bool(read[2])
            elif classify_shell_search(command):
                tc.kind = "search"
        elif tc.kind == "write":
            text = args.get("input", args.get("patch")) if isinstance(args, dict) else args
            targets = patch_targets(text)
            if targets:
                set_target(ctx, tc, targets[0])
                from ..fingerprint import internal, normalize_path
                tc.targets_written = [internal("path", normalize_path(x)) for x in targets[:50]]
        elif tc.kind == "read" and isinstance(args, dict):
            set_target(ctx, tc, args.get("path"))
            tc.full_read = True
        if call_id and not ctx.claim_tool_call(PROVIDER, call_id):
            s.counters["duplicate_tool_calls_across_inputs"] += 1
            return
        ev = Event("tool_call", inp.id, lineno, ts, "main", st.turn)
        ev.tool = tc
        stamp(ctx, ev, ts, st.last_ts)
        s.add_event(ev)
        if call_id:
            s.tool_index.setdefault(call_id, tc)
    elif pt in ("function_call_output", "custom_tool_call_output"):
        call_id = p.get("call_id") if isinstance(p.get("call_id"), str) else None
        tc = s.tool_index.get(call_id) if call_id else None
        output = p.get("output")
        text, items = text_of_blocks(output)
        if tc is None:
            s.counters["orphan_tool_results"] += 1
        else:
            apply_result(ctx, tc, text, items, _error_from_output(output, tc.command_head), ts, inp.id, lineno)
        if ctx.content_analysis:
            ctx.observe_text(text, "%s:L%d" % (inp.id, lineno), "tool result")
    elif pt == "message":
        role = clean(p.get("role"), 20) or "unknown"
        s.counters["messages_" + role] += 1
        ev = Event("message", inp.id, lineno, ts, "main", st.turn)
        ev.info = {"role": role[:20]}
        stamp(ctx, ev, ts, st.last_ts)
        s.add_event(ev)
        if ctx.content_analysis and role in ("user", "developer"):
            text, _ = text_of_blocks(p.get("content"))
            ctx.observe_text(text, ev.ref(), "%s message" % role[:20])
    elif pt == "web_search_call":
        tc = new_tool("web_search", p.get("id") if isinstance(p.get("id"), str) else None, "web")
        ev = Event("tool_call", inp.id, lineno, ts, "main", st.turn)
        ev.tool = tc
        stamp(ctx, ev, ts, st.last_ts)
        s.add_event(ev)
    elif isinstance(pt, str):
        s.counters["response_item_" + (clean(pt, 40) or "?")] += 1


def _event_msg(ctx, s, st, p, lineno, ts, obj):
    pt = p.get("type")
    inp = st.inp
    if pt == "token_count":
        _token_count(ctx, s, st, p, lineno, ts, obj)
    elif pt == "task_started":
        tid = p.get("turn_id") if isinstance(p.get("turn_id"), str) else None
        if tid:
            st.turn = tid
        ev = Event("turn_start", inp.id, lineno, ts, "main", st.turn)
        stamp(ctx, ev, ts, st.last_ts)
        s.add_event(ev)
    elif pt in ("task_complete", "turn_aborted"):
        tid = p.get("turn_id") if isinstance(p.get("turn_id"), str) else st.turn
        ev = Event("turn_end", inp.id, lineno, ts, "main", tid)
        ev.info = {"outcome": "completed" if pt == "task_complete" else "aborted"}
        stamp(ctx, ev, ts, st.last_ts)
        s.add_event(ev)
    elif pt == "user_message":
        ev = Event("prompt", inp.id, lineno, ts, "main", st.turn)
        stamp(ctx, ev, ts, st.last_ts)
        s.add_event(ev)
    elif pt == "exec_command_end":
        call_id = p.get("call_id") if isinstance(p.get("call_id"), str) else None
        tc = s.tool_index.get(call_id) if call_id else None
        code = p.get("exit_code")
        if tc is not None and isinstance(code, int) and not isinstance(code, bool):
            tc.is_error = _exit_is_error(code, tc.command_head)
    elif pt in ("error", "stream_error"):
        ev = Event("api_error", inp.id, lineno, ts, "main", st.turn)
        ev.info = {"status": None, "error_type": pt, "rate_limit_status": None, "rate_limit_type": None}
        stamp(ctx, ev, ts, st.last_ts)
        s.add_event(ev)
        if pt == "stream_error":
            r = Event("retry", inp.id, lineno, ts, "main", st.turn)
            r.info = {"attempt": None}
            stamp(ctx, r, ts, st.last_ts)
            s.add_event(r)
    elif pt in IGNORED_EVENT_MSGS:
        ctx.coverage.ignored_types["codex:event_msg:" + pt] += 1
        return None
    else:
        ctx.coverage.unknown_types["codex:event_msg:%s" % (clean(pt, 60) or "<missing>")] += 1
        return None
    return True


def _token_count(ctx, s, st, p, lineno, ts, obj):
    info = p.get("info")
    rl = p.get("rate_limits")
    if isinstance(rl, dict):
        s.counters["rate_limit_snapshots"] += 1
        for window in ("primary", "secondary"):
            w = rl.get(window)
            if isinstance(w, dict):
                used = w.get("used_percent")
                if isinstance(used, (int, float)) and not isinstance(used, bool):
                    key = "rate_limit_%s_max_used_percent" % window
                    s.meta[key] = max(s.meta.get(key, 0), float(used))
    if not isinstance(info, dict):
        return
    win = as_count(info.get("model_context_window"))
    if win:
        s.meta["model_context_window"] = max(s.meta.get("model_context_window", 0), win)
    tot = info.get("total_token_usage")
    if not isinstance(tot, dict):
        return
    present = tuple(as_count(tot.get(k)) is not None for k in KEYS)
    vals = tuple(as_count(tot.get(k)) or 0 for k in KEYS)
    if st.cum_prev is not None and vals == st.cum_prev and present == st.present_prev:
        st.repeats += 1
        return
    # A reset (resume or fork) is decided on input and on input plus output only; a dip in one
    # other field is clamped to zero and warned about instead of restarting the segment.
    if st.cum_prev is None or vals[0] < st.cum_prev[0] or vals[0] + vals[3] < st.cum_prev[0] + st.cum_prev[3]:
        st.segments += 1
        if st.cum_prev is not None:
            for i in range(len(KEYS)):
                st.seg_sum[i] += st.cum_prev[i]
        delta = list(vals)
        known = list(present)
    else:
        delta, known = [], []
        dipped = False
        for i in range(len(KEYS)):
            d = vals[i] - st.cum_prev[i]
            if d < 0:
                dipped = True
                d = 0
            delta.append(d)
            known.append(present[i] and st.present_prev[i])
        if dipped:
            st.dips += 1
    st.cum_prev = vals
    st.present_prev = present
    last = info.get("last_token_usage")
    single = False
    if isinstance(last, dict):
        for i, k in enumerate(KEYS):
            st.last_sum[i] += as_count(last.get(k)) or 0
        single = as_count(last.get("input_tokens")) == delta[0] and as_count(last.get("output_tokens")) == delta[3]
    u = usage_from_counts(*[delta[i] if known[i] else None for i in range(len(KEYS))], None, s)
    ev = Event("usage_increment", st.inp.id, lineno, ts, "main", st.turn)
    ev.model = st.model
    ev.usage = u
    ev.info = {"single_request": bool(single)}
    ev.method = "cumulative_delta"
    ev.dedupe_key = ("cx-cum", obj.get("timestamp") if isinstance(obj.get("timestamp"), str) else lineno, vals)
    stamp(ctx, ev, ts, st.last_ts)
    st.pending.append(ev)


def _record(ctx, s, st, p, lineno, ts):
    st.records += 1
    u, vals = _usage_dict(p.get("usage"), s)
    if u is None:
        s.counters["records_without_usage"] += 1
        return
    for i in range(len(KEYS)):
        st.rec_seen_sum[i] += vals[i]
    rid = p.get("response_id") if isinstance(p.get("response_id"), str) else None
    tid = clean(p.get("turn_id"), 80) or st.turn
    thread = clean(p.get("thread_id"), 60)
    agent_id = "main"
    if thread and thread.lower() != s.id and thread != s.meta.get("session_meta_id"):
        agent_id = "thread:" + thread[:40]
        a = s.agent(agent_id, "thread")
        if a.parent_id is None:
            a.parent_id = "main"
            a.link_basis = "token_usage_record.thread_id (semantics unverified)"
    model = clean(p.get("model")) or st.turn_models.get(tid) or st.model
    ev = Event("request", st.inp.id, lineno, ts, agent_id, tid)
    ev.model = model
    ev.usage = u
    ev.method = "response_record"
    if rid:
        ev.dedupe_key = ("cx-resp", rid)
    else:
        ev.dedupe_key = ("cx-rec-line", st.inp.id, lineno)
        s.counters["records_without_response_id"] += 1
    stamp(ctx, ev, ts, st.last_ts)
    before = s.dedupe["duplicate_records"]
    s.add_usage(ev, policy="max")
    if s.dedupe["duplicate_records"] > before:
        s.counters["duplicate_response_records"] += 1
    else:
        for i in range(len(KEYS)):
            st.rec_sum[i] += vals[i]
    ttu = p.get("thread_token_usage")
    if isinstance(ttu, dict):
        tvals = tuple(as_count(ttu.get(k)) or 0 for k in KEYS)
        key = thread or "main"
        prev = st.thread_max.get(key)
        if prev is None or sum(tvals) > sum(prev):
            st.thread_max[key] = tvals


def _finish(ctx, s, st):
    if st.backwards:
        ctx.warnings.add("clock_skew", "%s: %d timestamp(s) earlier than preceding lines; events were "
                         "stable-sorted by timestamp" % (st.inp.ref, st.backwards))
    if st.missing_ts:
        ctx.warnings.add("missing_timestamps", "%s: %d line(s) without a usable timestamp"
                         % (st.inp.ref, st.missing_ts))
    cum_final = None
    if st.cum_prev is not None:
        cum_final = [st.seg_sum[i] + st.cum_prev[i] for i in range(len(KEYS))]
    s.meta["cumulative_segments"] = st.segments
    s.meta["repeated_cumulative_events"] = st.repeats
    if st.dips:
        ctx.warnings.add("cumulative_field_dip", "%s: %d cumulative token_count event(s) decreased in one field "
                         "while input grew; the dip was clamped to zero, not treated as a reset" % (st.inp.ref, st.dips))
    records_incomplete = False
    if st.records and cum_final is not None:
        for i in (0, 3):
            gap = cum_final[i] - st.rec_seen_sum[i]
            if gap > max(1, 0.01 * cum_final[i]):
                records_incomplete = True
    if st.records and records_incomplete and st.pending:
        dropped = [ev for ev in s.events if ev.kind == "request" and ev.method == "response_record"
                   and ev.input_id == st.inp.id]
        drop_ids = {id(ev) for ev in dropped}
        s.events = [ev for ev in s.events if id(ev) not in drop_ids]
        for ev in dropped:
            s.usage_index.pop(ev.dedupe_key, None)
        s.dedupe["unique_records"] -= len(dropped)
        s.method = "cumulative_total_token_usage"
        s.meta["records_incomplete"] = True
        for ev in st.pending:
            s.add_usage(ev, policy="min")
        for i, field in ((0, "input_tokens"), (3, "output_tokens")):
            s.cross_checks.append(_check("records_vs_cumulative_total_token_usage", field, st.rec_seen_sum[i], cum_final[i]))
        ctx.warnings.add("records_incomplete", "%s: token_usage_record lines cover only part of the cumulative usage "
                         "(input %d of %d); totals use the cumulative counters and per-response detail is partial"
                         % (st.inp.ref, st.rec_seen_sum[0], cum_final[0]))
    elif st.records:
        s.method = "token_usage_record"
        rec_input, rec_output = st.rec_sum[0], st.rec_sum[3]
        if st.thread_max:
            t_in = sum(v[0] for v in st.thread_max.values())
            t_out = sum(v[3] for v in st.thread_max.values())
            s.cross_checks.append(_check("records_vs_max_thread_token_usage", "input_tokens", rec_input, t_in))
            s.cross_checks.append(_check("records_vs_max_thread_token_usage", "output_tokens", rec_output, t_out))
        if cum_final is not None:
            s.cross_checks.append(_check("records_vs_cumulative_total_token_usage", "input_tokens", rec_input, cum_final[0]))
            s.cross_checks.append(_check("records_vs_cumulative_total_token_usage", "output_tokens", rec_output, cum_final[3]))
    elif st.pending:
        s.method = "cumulative_total_token_usage"
        for ev in st.pending:
            s.add_usage(ev, policy="min")
        s.cross_checks.append(_check("sum_last_token_usage_vs_cumulative", "input_tokens", st.last_sum[0], cum_final[0]))
        s.cross_checks.append(_check("sum_last_token_usage_vs_cumulative", "output_tokens", st.last_sum[3], cum_final[3]))
        if st.segments > 1:
            ctx.warnings.add("cumulative_reset", "%s: cumulative token counter decreased %d time(s) (resume or "
                             "fork); each segment was counted from zero" % (st.inp.ref, st.segments - 1))
    else:
        s.method = s.method or "none"
        ctx.warnings.add("no_usage", "%s: no token usage records found" % st.inp.ref)
    s.reasoning_relation = "subset_of_output"


def _check(name, field, method_value, reference_value):
    gap = None
    pct = None
    if method_value is not None and reference_value is not None:
        gap = reference_value - method_value
        pct = round(100.0 * gap / reference_value, 3) if reference_value else None
    return {"check": name, "field": field, "method_value": method_value,
            "reference_value": reference_value, "gap": gap, "gap_percent": pct}
