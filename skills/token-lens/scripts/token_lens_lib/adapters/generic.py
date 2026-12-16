"""Generic JSON/JSONL adapter driven by a mapping file of JSON pointers.

The mapping declares semantics explicitly because field names alone do not
tell whether counters are incremental or cumulative, whether cached input is
part of input, or how reasoning relates to output.

Mapping (JSON):
{
  "schema": "token-lens.mapping", "schema_version": "1.0.0",
  "format": "jsonl" | "json",
  "records": "/pointer/to/array"            (json only; "" = top-level array),
  "filter": {"pointer": "/kind", "equals": "llm"}   (optional),
  "fields": {"timestamp", "session_id", "agent_id", "parent_agent_id", "event_id", "turn_id",
             "model", "input_tokens", "cached_input_tokens", "cache_write_tokens",
             "output_tokens", "reasoning_tokens", "cost_usd", "tool_name", "tool_call_id",
             "tool_error", "tool_result_chars"}   (each a JSON pointer),
  "semantics": {"usage_mode": "incremental" | "cumulative",
                "cached_input": "subset_of_input" | "separate",
                "reasoning": "subset_of_output" | "separate" | "unknown",
                "dedupe": "event_id" | "none"}
}

The experimental "otel-genai" preset reads OTLP JSON spans using the
OpenTelemetry GenAI attribute names; its semantics (input includes cached
input) are UNVERIFIED and labelled.
"""

import json
import os

from ..errors import InputError, UsageError
from ..inputs import LineReader, check_input_file, hash_file
from ..model import Event, Usage
from ..util import as_count, as_number, parse_time
from .base import new_tool, stamp

ADAPTER_VERSION = "generic/1"
PROVIDER = "generic"
FIELDS = {"timestamp", "session_id", "agent_id", "parent_agent_id", "event_id", "turn_id", "model",
          "input_tokens", "cached_input_tokens", "cache_write_tokens", "output_tokens", "reasoning_tokens",
          "cost_usd", "tool_name", "tool_call_id", "tool_error", "tool_result_chars"}
SEMANTICS = {"usage_mode": ("incremental", "cumulative"),
             "cached_input": ("subset_of_input", "separate"),
             "reasoning": ("subset_of_output", "separate", "unknown"),
             "dedupe": ("event_id", "none")}
OTEL_PRESET = {
    "schema": "token-lens.mapping", "schema_version": "1.0.0", "format": "otel",
    "fields": {"timestamp": "/startTimeUnixNano", "session_id": "/attributes/gen_ai.conversation.id",
               "agent_id": "/attributes/gen_ai.agent.id", "event_id": "/spanId",
               "model": "/attributes/gen_ai.response.model",
               "input_tokens": "/attributes/gen_ai.usage.input_tokens",
               "cached_input_tokens": "/attributes/gen_ai.usage.cache_read.input_tokens",
               "cache_write_tokens": "/attributes/gen_ai.usage.cache_creation.input_tokens",
               "output_tokens": "/attributes/gen_ai.usage.output_tokens",
               "tool_name": "/attributes/gen_ai.tool.name", "tool_call_id": "/attributes/gen_ai.tool.call.id"},
    "semantics": {"usage_mode": "incremental", "cached_input": "subset_of_input", "reasoning": "unknown",
                  "dedupe": "event_id"},
}


def resolve(doc, pointer):
    """RFC 6901 JSON pointer lookup; returns None when absent. Keys may contain dots."""
    if pointer in ("", None):
        return doc
    if not pointer.startswith("/"):
        return None
    cur = doc
    for raw in pointer[1:].split("/"):
        key = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(cur, dict):
            if key not in cur:
                return None
            cur = cur[key]
        elif isinstance(cur, list) and key.isdigit() and int(key) < len(cur):
            cur = cur[int(key)]
        else:
            return None
    return cur


def validate_mapping(m):
    errs = []
    if not isinstance(m, dict):
        return ["mapping must be a JSON object"]
    if m.get("schema") != "token-lens.mapping":
        errs.append("schema must be 'token-lens.mapping'")
    if m.get("format") not in ("jsonl", "json", "otel"):
        errs.append("format must be 'jsonl' or 'json'")
    fields = m.get("fields")
    if not isinstance(fields, dict) or not fields:
        errs.append("fields must be a non-empty object")
    else:
        for k, v in fields.items():
            if k not in FIELDS:
                errs.append("unknown field %r" % k)
            elif not isinstance(v, str) or (v and not v.startswith("/")):
                errs.append("field %r must be a JSON pointer starting with '/'" % k)
        if not any(k in fields for k in ("input_tokens", "output_tokens", "tool_name")):
            errs.append("map at least input_tokens, output_tokens or tool_name")
    sem = m.get("semantics")
    if not isinstance(sem, dict):
        errs.append("semantics must be an object")
    else:
        for k, allowed in SEMANTICS.items():
            if k in ("usage_mode", "cached_input") and k not in sem:
                errs.append("semantics.%s is required (%s)" % (k, " or ".join(allowed)))
            if k in sem and sem[k] not in allowed:
                errs.append("semantics.%s must be one of %s" % (k, ", ".join(allowed)))
    flt = m.get("filter")
    if flt is not None and (not isinstance(flt, dict) or not isinstance(flt.get("pointer"), str)):
        errs.append("filter must be {pointer, equals}")
    return errs


def load_mapping(path):
    real, _ = check_input_file(path, 4 * 1024 * 1024)
    try:
        with open(real, "r", encoding="utf-8") as fh:
            m = json.load(fh)
    except ValueError:
        raise UsageError("mapping file is not valid JSON")
    errs = validate_mapping(m)
    if errs:
        raise UsageError("invalid mapping: " + "; ".join(errs[:6]))
    return m


def _flatten_otel(doc):
    """Yield span dicts with flattened attributes from OTLP JSON."""
    def val(v):
        if not isinstance(v, dict):
            return v
        for k in ("stringValue", "boolValue", "doubleValue"):
            if k in v:
                return v[k]
        if "intValue" in v:
            try:
                return int(v["intValue"])
            except (TypeError, ValueError):
                return None
        return None

    for rs in doc.get("resourceSpans") or doc.get("resource_spans") or []:
        if not isinstance(rs, dict):
            continue
        for ss in rs.get("scopeSpans") or rs.get("scope_spans") or []:
            if not isinstance(ss, dict):
                continue
            for span in ss.get("spans") or []:
                if not isinstance(span, dict):
                    continue
                attrs = {}
                raw = span.get("attributes")
                if isinstance(raw, list):
                    for a in raw:
                        if isinstance(a, dict) and isinstance(a.get("key"), str):
                            attrs[a["key"]] = val(a.get("value"))
                elif isinstance(raw, dict):
                    attrs = dict(raw)
                out = dict(span)
                out["attributes"] = attrs
                ns = span.get("startTimeUnixNano")
                try:
                    out["startTimeUnixNano"] = int(ns) / 1e9 if ns is not None else None
                except (TypeError, ValueError):
                    out["startTimeUnixNano"] = None
                yield out


class _Stream:
    def __init__(self):
        self.prev = None
        self.resets = 0
        self.repeats = 0
        self.records = 0


def parse(ctx, path, ref, mapping=None, preset=None):
    if preset == "otel-genai":
        m = OTEL_PRESET
        ctx.warnings.add("otel_preset_experimental", "OpenTelemetry GenAI preset is experimental: attribute "
                         "semantics (input includes cached input; cache attribute names) are unverified")
    elif mapping:
        m = load_mapping(mapping)
    else:
        raise UsageError("generic input needs --mapping FILE or --preset otel-genai")
    fields, sem = m["fields"], m["semantics"]
    inp = ctx.new_input("generic-" + m["format"], path, ref)
    records = _records(ctx, inp, m, path)
    streams = {}
    sessions = set()
    last_ts = [None]
    flt = m.get("filter")
    for loc, rec in records:
        if flt and resolve(rec, flt["pointer"]) != flt.get("equals"):
            ctx.coverage.ignored_types["generic:filtered"] += 1
            continue
        g = {k: resolve(rec, p) for k, p in fields.items()}
        sid = str(g.get("session_id") or "generic")[:80]
        sessions.add(sid)
        s = ctx.session(PROVIDER, sid, ADAPTER_VERSION)
        if inp.id not in s.inputs:
            s.inputs.append(inp.id)
        s.method = "mapping_" + sem["usage_mode"]
        s.reasoning_relation = sem.get("reasoning", "unknown")
        agent_id = str(g.get("agent_id") or "main")[:80]
        parent = g.get("parent_agent_id")
        a = s.agent(agent_id, "subagent" if parent else "main")
        if parent and a.parent_id is None:
            a.parent_id = str(parent)[:80]
            a.link_basis = "mapping parent_agent_id"
        ts = parse_time(g.get("timestamp")) if not isinstance(g.get("timestamp"), float) else g.get("timestamp")
        model = g.get("model") if isinstance(g.get("model"), str) else None
        turn = str(g["turn_id"])[:80] if g.get("turn_id") is not None else None
        ctx.coverage.entry_types["generic:record"] += 1
        vals = [as_count(g.get(k)) for k in ("input_tokens", "cached_input_tokens", "cache_write_tokens",
                                             "output_tokens", "reasoning_tokens")]
        if any(v is not None for v in vals):
            if sem["usage_mode"] == "cumulative":
                st = streams.setdefault((sid, agent_id), _Stream())
                cur = tuple(v or 0 for v in vals)
                st.records += 1
                if st.prev is not None and cur == st.prev:
                    st.repeats += 1
                    vals = None
                elif st.prev is not None and any(c < p for c, p in zip(cur, st.prev)):
                    st.resets += 1
                    vals = list(cur)
                elif st.prev is not None:
                    vals = [c - p for c, p in zip(cur, st.prev)]
                else:
                    vals = list(cur)
                st.prev = cur
            if vals is not None:
                inp_t, cached, cw, out, reas = vals
                uncached = inp_t
                if sem["cached_input"] == "subset_of_input" and inp_t is not None:
                    uncached = max(0, inp_t - (cached or 0))
                u = Usage(uncached, cached, cw, None, None, out, reas, sem.get("reasoning", "unknown"))
                ev = Event("request" if sem["usage_mode"] == "incremental" else "usage_increment",
                           inp.id, loc, ts, agent_id, turn)
                ev.model = model[:120] if model else None
                ev.usage = u
                ev.method = s.method
                eid = g.get("event_id")
                if sem.get("dedupe", "event_id") == "event_id" and eid is not None:
                    ev.dedupe_key = ("gen", sid, str(eid))
                else:
                    ev.dedupe_key = ("gen-loc", inp.id, loc)
                cost = as_number(g.get("cost_usd"))
                if cost is not None and cost >= 0:
                    ev.recorded_cost = cost
                stamp(ctx, ev, ts, last_ts)
                s.add_usage(ev, policy="max" if sem["usage_mode"] == "incremental" else "min")
                if model:
                    a.models[model[:120]] += 1
        if isinstance(g.get("tool_name"), str):
            tc = new_tool(g["tool_name"], str(g.get("tool_call_id")) if g.get("tool_call_id") is not None else None, "other")
            chars = as_count(g.get("tool_result_chars"))
            if chars is not None:
                tc.has_result = True
                tc.result_chars = chars
            if isinstance(g.get("tool_error"), bool):
                tc.has_result = True
                tc.is_error = g["tool_error"]
            ev = Event("tool_call", inp.id, loc, ts, agent_id, turn)
            ev.tool = tc
            stamp(ctx, ev, ts, last_ts)
            s.add_event(ev)
        if ts is not None:
            last_ts[0] = ts
    for (sid, agent_id), st in streams.items():
        if st.records >= 5 and st.resets > 0.3 * st.records:
            ctx.warnings.add("suspected_incremental_counter", "session %s agent %s: values declared cumulative "
                             "decreased in %d of %d records; the field may be per-request" % (sid, agent_id, st.resets, st.records))
    ctx.budget.files += 1
    return sessions


def _records(ctx, inp, m, path):
    if m["format"] == "jsonl":
        reader = LineReader(inp, ctx.budget, ctx.coverage, ctx.warnings)
        for lineno, obj in reader:
            yield lineno, obj
        return
    sha, ckey = hash_file(path, ctx.budget.max_file_bytes)
    inp.sha256, inp.content_key = sha, ckey
    inp.bytes = os.path.getsize(path)
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            doc = json.load(fh)
    except ValueError:
        raise InputError("generic JSON input is not valid JSON")
    inp.status = "read"
    if m["format"] == "otel":
        items = list(_flatten_otel(doc)) if isinstance(doc, dict) else []
    else:
        items = resolve(doc, m.get("records", ""))
    if not isinstance(items, list):
        raise InputError("mapping 'records' pointer does not resolve to a list")
    for i, rec in enumerate(items):
        ctx.coverage.lines_total += 1
        if not ctx.budget.charge_event():
            break
        if isinstance(rec, dict):
            ctx.coverage.records_parsed += 1
            yield "r%d" % i, rec
        else:
            ctx.coverage.non_object_records += 1
