"""OpenCode adapter: SQLite store (session_v2, session_message, session_part).

Verified against the OpenCode source (anomalyco/opencode, dev, 2026-12-16):
* packages/core/src/session/usage.ts: tokens.input = non-cached input,
  tokens.output = visible output tokens, tokens.reasoning separate; catalog
  cost charges (output + reasoning) at the output rate. Cost is Money.USD.
* packages/schema/src/token-usage.ts: total = input + output + reasoning +
  cache.read + cache.write, so reasoning is additional to output.
* packages/schema/src/session-message.ts: each assistant message is one
  model step with tokens, cost, retry, error and content[] tool parts;
  compaction messages carry the usage of the compaction request; idle
  messages mark the end of a turn with an outcome.
Recorded tokens may be rescaled to the provider-reported context size
(usage.ts record()), so they can differ slightly from billed tokens.

The database is opened read-only and an SQLite authorizer allows reads of
an explicit table and column allowlist only. Credential and account tables
can never be read through this connection.
"""

import json
import os
import pathlib
import sqlite3

from ..errors import InputError, UsageError
from ..inputs import hash_file
from ..model import Event, Usage
from ..util import as_count, as_number, parse_epoch
from .base import apply_result, new_tool, set_delegation, set_input, set_target, stamp, text_of_blocks

ADAPTER_VERSION = "opencode/1"
PROVIDER = "opencode"

ALLOWED_COLUMNS = {
    "session_v2": {"id", "project_id", "parent_id", "fork_session_id", "directory", "version", "agent",
                   "model", "cost", "tokens_input", "tokens_output", "tokens_reasoning",
                   "tokens_cache_read", "tokens_cache_write", "time_created", "time_updated",
                   "time_busy", "time_idle", "time_compacting", "time_archived"},
    "session_message": {"id", "session_id", "type", "seq", "time_created", "time_updated", "data"},
    "session_part": {"message_id", "session_id", "ordinal", "type", "call_id", "time_created", "data"},
}
_SCHEMA_TABLES = {"sqlite_master", "sqlite_schema", "sqlite_temp_master"}

TOOL_KINDS = {
    "read": "read", "view": "read",
    "glob": "search", "grep": "search", "list": "search", "ls": "search", "codesearch": "search",
    "write": "write", "edit": "write", "multiedit": "write", "patch": "write", "apply_patch": "write",
    "bash": "shell", "shell": "shell",
    "webfetch": "web", "websearch": "web",
    "task": "delegate",
    "todowrite": "meta", "todoread": "meta", "skill": "meta", "question": "meta",
}


class GuardedConnection:
    """sqlite3 connection with a read-only allowlist authorizer and a statement log."""

    def __init__(self, path):
        self.path = path
        self.denied = []
        self.statements = []
        self.immutable = False
        self.conn = self._open(False)
        try:
            self.conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        except sqlite3.DatabaseError:
            self.conn.close()
            self.conn = self._open(True)
            self.immutable = True
            self.conn.execute("SELECT count(*) FROM sqlite_master").fetchone()

    def _open(self, immutable):
        uri = pathlib.Path(os.path.abspath(self.path)).as_uri() + "?mode=ro"
        if immutable:
            uri += "&immutable=1"
        conn = sqlite3.connect(uri, uri=True, timeout=2.0)
        conn.set_authorizer(self._authorize)
        conn.set_trace_callback(self._trace)
        return conn

    def _trace(self, statement):
        if len(self.statements) < 500:
            self.statements.append(statement[:300])

    def _authorize(self, action, arg1, arg2, dbname, source):
        if action == sqlite3.SQLITE_READ:
            table = (arg1 or "").lower()
            if table in _SCHEMA_TABLES:
                return sqlite3.SQLITE_OK
            allowed = ALLOWED_COLUMNS.get(table)
            if allowed is not None and (not arg2 or arg2 in allowed):
                return sqlite3.SQLITE_OK
            if len(self.denied) < 50:
                self.denied.append("%s.%s" % (arg1, arg2))
            return sqlite3.SQLITE_DENY
        if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION):
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_PRAGMA:
            name = (arg1 or "").lower()
            if name == "table_info" and (arg2 or "").lower() in ALLOWED_COLUMNS:
                return sqlite3.SQLITE_OK
            if name == "query_only":
                return sqlite3.SQLITE_OK
        if len(self.denied) < 50:
            self.denied.append("action %s" % action)
        return sqlite3.SQLITE_DENY

    def tables(self):
        rows = self.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        return {r[0] for r in rows if isinstance(r[0], str)}

    def columns(self, table):
        if table not in ALLOWED_COLUMNS:
            raise ValueError("table not allowed")
        rows = self.conn.execute("PRAGMA table_info(%s)" % table).fetchall()
        return [r[1] for r in rows if r[1] in ALLOWED_COLUMNS[table]]

    def select(self, table, wanted, where=None, params=(), order=None):
        if table not in ALLOWED_COLUMNS:
            raise ValueError("table not allowed")
        cols = [c for c in wanted if c in ALLOWED_COLUMNS[table]]
        sql = "SELECT %s FROM %s" % (", ".join(cols), table)
        if where:
            sql += " WHERE " + where
        if order:
            sql += " ORDER BY " + order
        cur = self.conn.execute(sql, params)
        for row in cur:
            yield dict(zip(cols, row))

    def close(self):
        self.conn.close()


SESSION_COLS = ["id", "parent_id", "fork_session_id", "version", "agent", "model", "cost", "tokens_input",
                "tokens_output", "tokens_reasoning", "tokens_cache_read", "tokens_cache_write",
                "time_created", "time_updated", "time_busy", "time_idle", "time_compacting"]


def list_sessions(path, directory=None, limit=10):
    """Metadata-only session listing for discover. Reads session_v2 columns only."""
    g = GuardedConnection(path)
    try:
        if "session_v2" not in g.tables():
            raise InputError("not an OpenCode database with a session_v2 table")
        cols = g.columns("session_v2")
        want = [c for c in ("id", "parent_id", "directory", "time_created", "time_updated") if c in cols]
        rows = []
        for r in g.select("session_v2", want, order="time_updated DESC"):
            if directory is not None:
                d = r.get("directory")
                if not isinstance(d, str) or os.path.normcase(os.path.normpath(d)) != os.path.normcase(os.path.normpath(directory)):
                    continue
            rows.append({"id": r.get("id"), "is_child": bool(r.get("parent_id")),
                         "time_created": parse_epoch(r.get("time_created")),
                         "time_updated": parse_epoch(r.get("time_updated"))})
            if len(rows) >= limit:
                break
        return rows
    finally:
        g.close()


def parse_db(ctx, path, ref, session_id=None, include_children=True):
    inp = ctx.new_input("opencode-sqlite", path, ref)
    sha, ckey = hash_file(path, ctx.budget.max_file_bytes)
    inp.sha256 = sha
    inp.content_key = ckey
    inp.bytes = os.path.getsize(path)
    inp.note = "SQLite main file only; a -wal file, if present, is not part of this hash"
    try:
        g = GuardedConnection(path)
    except sqlite3.Error as exc:
        raise InputError("cannot open OpenCode database read-only: %s" % exc.__class__.__name__)
    try:
        if g.immutable:
            ctx.warnings.add("sqlite_immutable", "database opened with immutable=1 because a normal read-only "
                             "open failed; the snapshot may be slightly stale")
        tables = g.tables()
        if "session_v2" not in tables or "session_message" not in tables:
            raise InputError("not an OpenCode v2 database (session_v2 and session_message tables required)")
        scols = g.columns("session_v2")
        if not session_id:
            recent = [r.get("id") for r in g.select("session_v2", ["id", "time_updated"],
                                                     where="parent_id IS NULL", order="time_updated DESC")][:10]
            raise UsageError("OpenCode databases hold many sessions; pass --session ID. Recent root sessions: %s"
                             % (", ".join(str(x) for x in recent) or "none"))
        root_rows = list(g.select("session_v2", [c for c in SESSION_COLS if c in scols], where="id = ?",
                                  params=(session_id,)))
        if not root_rows:
            raise UsageError("session %r not found in the OpenCode database" % session_id)
        s = ctx.session(PROVIDER, session_id, ADAPTER_VERSION)
        s.inputs.append(inp.id)
        s.reasoning_relation = "separate"
        s.method = "message_tokens"
        has_parts = "session_part" in tables
        queue = [(root_rows[0], "main", None)]
        seen = set()
        while queue:
            row, agent_id, parent_agent = queue.pop(0)
            sid = row.get("id")
            if sid in seen:
                continue
            seen.add(sid)
            if len(seen) > ctx.budget.max_files:
                ctx.budget._hit("max_files (%d) reached; remaining child sessions not read" % ctx.budget.max_files)
                break
            kind = "main" if agent_id == "main" else "child_session"
            a = s.agent(agent_id, kind, parent_agent)
            if kind != "main":
                a.link_basis = "session_v2.parent_id"
                if isinstance(row.get("agent"), str):
                    a.label = row["agent"][:60]
            _session_row(s, row, agent_id)
            _messages(ctx, g, s, inp, sid, agent_id, has_parts)
            if include_children and "parent_id" in scols:
                for child in g.select("session_v2", [c for c in SESSION_COLS if c in scols], where="parent_id = ?",
                                      params=(sid,), order="time_created"):
                    queue.append((child, "child:" + str(child.get("id"))[:60], agent_id))
            if ctx.budget.stopped():
                break
        _cross_check(s)
        if g.denied:
            ctx.security.add("sqlite_read_denied", "authorizer denied %d read(s) outside the allowlist"
                             % len(g.denied), "refused")
        ctx.options.setdefault("_sqlite_statements", []).extend(g.statements)
        inp.status = "read"
        ctx.budget.files += 1
        return {session_id}
    finally:
        g.close()


def _session_row(s, row, agent_id):
    rec = s.recorded.setdefault("session_rows", {})
    rec[agent_id] = {
        "cost": as_number(row.get("cost")),
        "input": as_count(row.get("tokens_input")),
        "output": as_count(row.get("tokens_output")),
        "reasoning": as_count(row.get("tokens_reasoning")),
        "cache_read": as_count(row.get("tokens_cache_read")),
        "cache_write": as_count(row.get("tokens_cache_write")),
        "time_busy_ms": as_count(row.get("time_busy")),
        "time_created": parse_epoch(row.get("time_created")),
        "time_updated": parse_epoch(row.get("time_updated")),
    }
    if agent_id == "main":
        if isinstance(row.get("version"), str):
            s.meta["version"] = row["version"][:40]
        if row.get("fork_session_id"):
            s.meta["forked"] = True


def _load_json(text, ctx, s):
    if not isinstance(text, str):
        return None
    if len(text) > ctx.budget.max_line_bytes:
        ctx.coverage.oversized_lines += 1
        return None
    try:
        obj = json.loads(text)
    except ValueError:
        ctx.coverage.corrupted_lines += 1
        return None
    return obj if isinstance(obj, dict) else None


def _messages(ctx, g, s, inp, sid, agent_id, has_parts):
    parts_by_msg = {}
    if has_parts:
        for prow in g.select("session_part", ["message_id", "ordinal", "type", "call_id", "data"],
                             where="session_id = ?", params=(sid,), order="message_id, ordinal"):
            obj = _load_json(prow.get("data"), ctx, s)
            if obj is not None:
                parts_by_msg.setdefault(prow.get("message_id"), []).append(obj)
    last_ts = [None]
    turn = [0]
    for row in g.select("session_message", ["id", "type", "seq", "time_created", "data"],
                        where="session_id = ?", params=(sid,), order="seq"):
        ctx.coverage.lines_total += 1
        if not ctx.budget.charge_event():
            break
        data = _load_json(row.get("data"), ctx, s)
        if data is None:
            continue
        ctx.coverage.records_parsed += 1
        mtype = row.get("type") if isinstance(row.get("type"), str) else data.get("type")
        mid = str(row.get("id"))[:80]
        message(ctx, s, inp, mid, mtype, data, row.get("time_created"), agent_id, last_ts, turn,
                parts_by_msg.get(row.get("id")))


def _time(data, key, fallback=None):
    t = data.get("time") if isinstance(data.get("time"), dict) else {}
    return parse_epoch(t.get(key)) if t.get(key) is not None else (parse_epoch(fallback) if fallback is not None else None)


def _usage(tokens):
    if not isinstance(tokens, dict):
        return None
    cache = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
    return Usage(as_count(tokens.get("input")), as_count(cache.get("read")), as_count(cache.get("write")),
                 None, None, as_count(tokens.get("output")), as_count(tokens.get("reasoning")), "separate")


def _model_id(data):
    m = data.get("model")
    if isinstance(m, dict) and isinstance(m.get("id"), str):
        return m["id"][:120], (m.get("providerID")[:60] if isinstance(m.get("providerID"), str) else None)
    if isinstance(data.get("modelID"), str):
        return data["modelID"][:120], data.get("providerID")[:60] if isinstance(data.get("providerID"), str) else None
    return None, None


def message(ctx, s, inp, mid, mtype, data, row_created, agent_id, last_ts, turn, parts):
    """Normalize one OpenCode message (v2 session_message data)."""
    ts = _time(data, "created", row_created)
    loc = mid
    turn_id = "t%d" % turn[0] if turn[0] else None
    ctx.coverage.entry_types["opencode:%s" % (mtype if isinstance(mtype, str) else "<missing>")[:40]] += 1
    if mtype in ("assistant", "compaction"):
        model, provider_id = _model_id(data)
        if model:
            s.agent(agent_id).models[model] += 1
            if provider_id:
                s.meta.setdefault("model_providers", {})[model] = provider_id
        u = _usage(data.get("tokens"))
        if u is not None:
            ev = Event("request", inp.id, loc, ts, agent_id, turn_id)
            ev.model = model
            ev.usage = u
            ev.method = "message_tokens" if mtype == "assistant" else "compaction_usage"
            ev.dedupe_key = ("oc-msg", mid)
            cost = as_number(data.get("cost"))
            if cost is not None and cost >= 0:
                ev.recorded_cost = cost
            completed = _time(data, "completed")
            ev.info = {"finish": data.get("finish")[:40] if isinstance(data.get("finish"), str) else None,
                       "completed": completed}
            stamp(ctx, ev, ts, last_ts)
            s.add_usage(ev, policy="max")
            if completed is not None:
                s.agent(agent_id).touch(completed)
        if mtype == "compaction":
            ev = Event("compaction", inp.id, loc, ts, agent_id, turn_id)
            ev.info = {"trigger": data.get("reason")[:20] if isinstance(data.get("reason"), str) else None,
                       "pre_tokens": None, "status": data.get("status")[:20] if isinstance(data.get("status"), str) else None}
            stamp(ctx, ev, ts, last_ts)
            s.add_event(ev)
        if isinstance(data.get("error"), dict):
            ev = Event("api_error", inp.id, loc, ts, agent_id, turn_id)
            err = data["error"]
            name = err.get("name") or err.get("type") or err.get("_tag")
            ev.info = {"status": as_count((err.get("data") or {}).get("statusCode")) if isinstance(err.get("data"), dict) else None,
                       "error_type": name[:60] if isinstance(name, str) else "error",
                       "rate_limit_status": None, "rate_limit_type": None}
            stamp(ctx, ev, ts, last_ts)
            s.add_event(ev)
        if isinstance(data.get("retry"), dict):
            ev = Event("retry", inp.id, loc, parse_epoch(data["retry"].get("at")) or ts, agent_id, turn_id)
            ev.info = {"attempt": as_count(data["retry"].get("attempt"))}
            stamp(ctx, ev, ev.ts, last_ts)
            s.add_event(ev)
        content = data.get("content") if isinstance(data.get("content"), list) else []
        if not content and parts:
            content = parts
        for i, part in enumerate(content):
            if isinstance(part, dict) and part.get("type") == "tool":
                _tool_part(ctx, s, inp, "%s#%d" % (mid, i), part, ts, agent_id, turn_id, last_ts)
            elif isinstance(part, dict) and part.get("type") == "text" and ctx.content_analysis:
                ctx.observe_text(part.get("text"), "%s:%s" % (inp.id, mid), "assistant text")
    elif mtype == "user":
        turn[0] += 1
        ev = Event("prompt", inp.id, loc, ts, agent_id, "t%d" % turn[0])
        text = data.get("text") if isinstance(data.get("text"), str) else ""
        ev.info = {"chars": len(text)}
        stamp(ctx, ev, ts, last_ts)
        s.add_event(ev)
        if ctx.content_analysis:
            ctx.observe_text(text, ev.ref(), "user message")
    elif mtype == "idle":
        ev = Event("turn_end", inp.id, loc, ts, agent_id, turn_id)
        outcome = data.get("outcome")
        ev.info = {"outcome": outcome[:20] if isinstance(outcome, str) else None}
        stamp(ctx, ev, ts, last_ts)
        s.add_event(ev)
    elif isinstance(mtype, str):
        s.counters["messages_" + mtype[:30]] += 1
        if ctx.content_analysis and isinstance(data.get("text"), str):
            ctx.observe_text(data.get("text"), "%s:%s" % (inp.id, mid), "%s message" % mtype[:30])
    if ts is not None:
        last_ts[0] = ts


def _tool_part(ctx, s, inp, loc, part, msg_ts, agent_id, turn_id, last_ts):
    name = part.get("name") if isinstance(part.get("name"), str) else (part.get("tool") if isinstance(part.get("tool"), str) else "unknown")
    call_id = part.get("id") if isinstance(part.get("id"), str) else (part.get("callID") if isinstance(part.get("callID"), str) else None)
    kind = TOOL_KINDS.get(name.lower()) or ("mcp" if "mcp" in name.lower() else "other")
    tc = new_tool(name, call_id, kind)
    state = part.get("state") if isinstance(part.get("state"), dict) else {}
    args = state.get("input")
    set_input(ctx, tc, args if args is not None else {})
    if isinstance(args, dict):
        if kind == "read":
            set_target(ctx, tc, args.get("filePath") or args.get("path"))
            tc.full_read = args.get("offset") is None and args.get("limit") is None
            tc.range_key = None if tc.full_read else repr((args.get("offset"), args.get("limit")))
        elif kind == "write":
            set_target(ctx, tc, args.get("filePath") or args.get("path"))
            tc.targets_written = [tc.target_digest] if tc.target_digest else None
        elif kind == "search":
            set_target(ctx, tc, args.get("path"))
        elif kind == "delegate":
            set_delegation(ctx, tc, args.get("prompt"), args.get("subagent_type") or args.get("subagentType"))
    times = part.get("time") if isinstance(part.get("time"), dict) else {}
    ts = parse_epoch(times.get("created")) or msg_ts
    ev = Event("tool_call", inp.id, loc, ts, agent_id, turn_id)
    ev.tool = tc
    stamp(ctx, ev, ts, last_ts)
    s.add_event(ev)
    status = state.get("status")
    if status in ("completed", "error"):
        text, items = text_of_blocks(state.get("content") if state.get("content") is not None else state.get("output"))
        apply_result(ctx, tc, text, items, status == "error", parse_epoch(times.get("completed")) or ts, inp.id, loc)
        if ctx.content_analysis:
            ctx.observe_text(text, ev.ref(), "tool result")
    meta = state.get("metadata") if isinstance(state.get("metadata"), dict) else {}
    child = meta.get("sessionId") or meta.get("sessionID")
    if kind == "delegate" and isinstance(child, str):
        tc.delegate_agent = "child:" + child[:60]
    if call_id:
        s.tool_index.setdefault(call_id, tc)


def _cross_check(s):
    rows = s.recorded.get("session_rows", {})
    sums = {}
    for ev in s.events:
        if ev.kind != "request" or ev.usage is None:
            continue
        agg = sums.setdefault(ev.agent_id, {"input": 0, "output": 0, "reasoning": 0, "cache_read": 0,
                                            "cache_write": 0, "cost": 0.0})
        u = ev.usage
        agg["input"] += u.input_uncached or 0
        agg["output"] += u.output_total or 0
        agg["reasoning"] += u.reasoning or 0
        agg["cache_read"] += u.cache_read or 0
        agg["cache_write"] += u.cache_write or 0
        agg["cost"] += ev.recorded_cost or 0.0
    for agent_id, row in sorted(rows.items()):
        agg = sums.get(agent_id, {})
        for field in ("input", "output", "reasoning", "cache_read", "cache_write", "cost"):
            ref = row.get(field)
            val = agg.get(field, 0)
            if ref is None:
                continue
            gap = ref - val
            s.cross_checks.append({
                "check": "session_v2_aggregate_vs_message_sum", "agent": agent_id, "field": field,
                "method_value": round(val, 6) if isinstance(val, float) else val,
                "reference_value": round(ref, 6) if isinstance(ref, float) else ref,
                "gap": round(gap, 6) if isinstance(gap, float) else gap,
                "gap_percent": round(100.0 * gap / ref, 3) if ref else None,
            })


def parse_export(ctx, path, ref, max_bytes):
    """Parse `opencode export` JSON (undocumented upstream; defensive, UNVERIFIED shape)."""
    inp = ctx.new_input("opencode-export-json", path, ref)
    sha, ckey = hash_file(path, max_bytes)
    inp.sha256, inp.content_key = sha, ckey
    inp.bytes = os.path.getsize(path)
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        try:
            doc = json.load(fh)
        except ValueError:
            raise InputError("export file is not valid JSON")
    if not isinstance(doc, dict) or not isinstance(doc.get("messages"), list):
        raise InputError("export JSON has no messages list")
    info = doc.get("info") if isinstance(doc.get("info"), dict) else (doc.get("session") if isinstance(doc.get("session"), dict) else {})
    sid = info.get("id") if isinstance(info.get("id"), str) else os.path.basename(path)
    s = ctx.session(PROVIDER, sid[:80], ADAPTER_VERSION)
    s.inputs.append(inp.id)
    s.reasoning_relation = "separate"
    s.method = "message_tokens"
    s.agent("main", "main")
    ctx.warnings.add("opencode_export_unverified", "opencode export format is undocumented upstream; parsed "
                     "defensively (v2 message objects, or v1 {info, parts} objects)")
    last_ts, turn = [None], [0]
    for i, m in enumerate(doc["messages"]):
        if not isinstance(m, dict):
            continue
        ctx.coverage.lines_total += 1
        if not ctx.budget.charge_event():
            break
        ctx.coverage.records_parsed += 1
        if isinstance(m.get("info"), dict):
            v1 = m["info"]
            data = dict(v1)
            data["type"] = v1.get("role")
            data["model"] = {"id": v1.get("modelID"), "providerID": v1.get("providerID")}
            parts = m.get("parts") if isinstance(m.get("parts"), list) else []
            conv = []
            for p in parts:
                if isinstance(p, dict) and p.get("type") == "tool":
                    stt = p.get("state") if isinstance(p.get("state"), dict) else {}
                    conv.append({"type": "tool", "id": p.get("callID"), "name": p.get("tool"),
                                 "state": {"status": stt.get("status"), "input": stt.get("input"),
                                           "output": stt.get("output"), "content": None},
                                 "time": stt.get("time") if isinstance(stt.get("time"), dict) else {}})
            data["content"] = conv
            mid = str(v1.get("id") or i)
            message(ctx, s, inp, mid, data.get("type"), data, None, "main", last_ts, turn, None)
        else:
            mid = str(m.get("id") or i)
            message(ctx, s, inp, mid, m.get("type"), m, None, "main", last_ts, turn, None)
    inp.status = "read"
    ctx.budget.files += 1
    return {s.id}
