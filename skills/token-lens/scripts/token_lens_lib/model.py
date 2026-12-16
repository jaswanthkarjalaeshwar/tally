"""Normalized event model shared by all adapters.

Adapters translate provider records into Session objects holding Events.
Token usage is normalized into five fields whose overlap rules are fixed:

* input_uncached: prompt tokens neither read from nor written to a cache.
* cache_read: prompt tokens served from a cache.
* cache_write: prompt tokens written to a cache (None when the provider does
  not report writes; unknown is never turned into zero).
* output_total: output tokens as reported by the provider.
* reasoning: reasoning tokens. reasoning_relation says whether they are a
  subset of output_total ("subset_of_output"), additional to it
  ("separate") or of unknown relation ("unknown").

prompt_total = input_uncached + cache_read + cache_write, and the output
that is billed is output_total, plus reasoning only when the relation is
"separate". No other field is ever added on top of these.
"""

import collections
import time

from .util import add_opt

USAGE_FIELDS = ("input_uncached", "cache_read", "cache_write", "cache_write_5m",
                "cache_write_1h", "output_total", "reasoning")


class Usage:
    __slots__ = USAGE_FIELDS + ("reasoning_relation", "web_search_requests", "speed",
                                "service_tier", "inference_geo", "provider_total")

    def __init__(self, input_uncached=None, cache_read=None, cache_write=None,
                 cache_write_5m=None, cache_write_1h=None, output_total=None,
                 reasoning=None, reasoning_relation="unknown", web_search_requests=None,
                 speed=None, service_tier=None, inference_geo=None, provider_total=None):
        self.input_uncached = input_uncached
        self.cache_read = cache_read
        self.cache_write = cache_write
        self.cache_write_5m = cache_write_5m
        self.cache_write_1h = cache_write_1h
        self.output_total = output_total
        self.reasoning = reasoning
        self.reasoning_relation = reasoning_relation
        self.web_search_requests = web_search_requests
        self.speed = speed
        self.service_tier = service_tier
        self.inference_geo = inference_geo
        self.provider_total = provider_total

    def prompt_total(self):
        total = 0
        known = False
        for v in (self.input_uncached, self.cache_read, self.cache_write):
            if v is not None:
                total += v
                known = True
        return total if known else None

    def billable_output(self):
        out = self.output_total
        if self.reasoning_relation == "separate" and self.reasoning is not None:
            out = add_opt(out, self.reasoning)
        return out

    def processed_total(self):
        return add_opt(self.prompt_total(), self.billable_output())

    def magnitude(self):
        return sum(v for v in (self.input_uncached, self.cache_read, self.cache_write,
                               self.output_total, self.reasoning) if v is not None)

    def key(self):
        return tuple(getattr(self, f) for f in USAGE_FIELDS)

    def is_zero(self):
        return self.magnitude() == 0

    def to_dict(self):
        return {
            "input_uncached": self.input_uncached,
            "cache_read": self.cache_read,
            "cache_write": self.cache_write,
            "cache_write_5m": self.cache_write_5m,
            "cache_write_1h": self.cache_write_1h,
            "output_total": self.output_total,
            "reasoning": self.reasoning,
            "reasoning_relation": self.reasoning_relation,
        }


class ToolCall:
    __slots__ = ("call_id", "name", "kind", "input_digest", "target_digest", "target_display",
                 "range_key", "full_read", "input_chars", "result_chars", "result_digest",
                 "result_items", "is_error", "has_result", "result_ts", "result_loc",
                 "result_input_id", "delegate_agent", "prompt_chars", "prompt_digest",
                 "subagent_type", "text_sample", "error_sample", "targets_written", "command_head")

    def __init__(self, call_id, name, kind):
        self.call_id = call_id
        self.name = name
        self.kind = kind
        self.input_digest = None
        self.target_digest = None
        self.target_display = None
        self.range_key = None
        self.full_read = False
        self.input_chars = 0
        self.result_chars = None
        self.result_digest = None
        self.result_items = 0
        self.is_error = None
        self.has_result = False
        self.result_ts = None
        self.result_loc = None
        self.result_input_id = None
        self.delegate_agent = None
        self.prompt_chars = None
        self.prompt_digest = None
        self.subagent_type = None
        self.text_sample = None
        self.error_sample = None
        self.targets_written = None
        self.command_head = None


class Event:
    __slots__ = ("seq", "order", "input_id", "loc", "session_id", "agent_id", "turn_id", "kind",
                 "ts", "model", "usage", "method", "dedupe_key", "tool", "info", "recorded_cost")

    def __init__(self, kind, input_id, loc, ts=None, agent_id="main", turn_id=None):
        self.seq = 0
        self.order = 0.0
        self.kind = kind
        self.input_id = input_id
        self.loc = loc
        self.ts = ts
        self.agent_id = agent_id
        self.turn_id = turn_id
        self.session_id = None
        self.model = None
        self.usage = None
        self.method = None
        self.dedupe_key = None
        self.tool = None
        self.info = None
        self.recorded_cost = None

    def ref(self):
        if isinstance(self.loc, int):
            return "%s:L%d" % (self.input_id, self.loc)
        return "%s:%s" % (self.input_id, self.loc)


class Agent:
    __slots__ = ("id", "parent_id", "kind", "label", "delegated_by", "first_ts", "last_ts",
                 "inputs", "models", "events", "link_basis")

    def __init__(self, agent_id, kind="main", parent_id=None):
        self.id = agent_id
        self.kind = kind
        self.parent_id = parent_id
        self.label = None
        self.delegated_by = None
        self.first_ts = None
        self.last_ts = None
        self.inputs = set()
        self.models = collections.Counter()
        self.events = 0
        self.link_basis = None

    def touch(self, ts):
        if ts is None:
            return
        if self.first_ts is None or ts < self.first_ts:
            self.first_ts = ts
        if self.last_ts is None or ts > self.last_ts:
            self.last_ts = ts


class Session:
    """One logical session (main agent plus linked subagents or child sessions)."""

    def __init__(self, provider, session_id, adapter_version):
        self.provider = provider
        self.id = session_id
        self.adapter_version = adapter_version
        self.inputs = []
        self.agents = {}
        self.events = []
        self.meta = {}
        self.method = None
        self.cross_checks = []
        self.recorded = {}
        self.tool_index = {}
        self.usage_index = {}
        self.dedupe = collections.Counter()
        self.counters = collections.Counter()
        self.notes = []
        self.reasoning_relation = "unknown"
        self.models_requested = collections.Counter()

    def agent(self, agent_id, kind="main", parent_id=None):
        a = self.agents.get(agent_id)
        if a is None:
            a = Agent(agent_id, kind, parent_id)
            self.agents[agent_id] = a
        return a

    def add_event(self, ev):
        ev.session_id = self.id
        self.events.append(ev)
        a = self.agent(ev.agent_id)
        a.events += 1
        a.inputs.add(ev.input_id)
        a.touch(ev.ts)
        return ev

    def add_usage(self, ev, policy="max"):
        """Add a usage-bearing event, deduplicating on ev.dedupe_key.

        policy "max" keeps the record with the larger token magnitude when
        duplicates disagree (streamed partial lines). policy "min" keeps the
        smaller one (cumulative deltas re-based at a file boundary). Returns
        the stored event or None when ev was a duplicate.
        """
        key = ev.dedupe_key
        existing = self.usage_index.get(key)
        if existing is None:
            self.usage_index[key] = ev
            self.dedupe["unique_records"] += 1
            self.add_event(ev)
            return ev
        self.dedupe["duplicate_records"] += 1
        same_input = existing.input_id == ev.input_id
        if same_input:
            self.dedupe["duplicates_same_input"] += 1
        else:
            self.dedupe["duplicates_across_inputs"] += 1
        if existing.usage is not None and ev.usage is not None and existing.usage.key() != ev.usage.key():
            self.dedupe["conflicting_duplicates"] += 1
            em, nm = existing.usage.magnitude(), ev.usage.magnitude()
            replace = nm > em if policy == "max" else nm < em
            if replace:
                existing.usage = ev.usage
                if ev.model and not existing.model:
                    existing.model = ev.model
        if existing.recorded_cost is None and ev.recorded_cost is not None:
            existing.recorded_cost = ev.recorded_cost
        return None

    def finalize(self):
        """Stable-sort events by effective timestamp, then parse order."""
        self.events.sort(key=lambda e: (e.order, e.seq))


class InputFile:
    __slots__ = ("id", "kind", "path", "ref", "sha256", "bytes", "provenance", "role",
                 "content_key", "status", "note")

    def __init__(self, input_id, kind, path, ref, provenance="user-supplied", role="main"):
        self.id = input_id
        self.kind = kind
        self.path = path
        self.ref = ref
        self.sha256 = None
        self.bytes = 0
        self.provenance = provenance
        self.role = role
        self.content_key = None
        self.status = "pending"
        self.note = None

    def to_dict(self):
        return {"id": self.id, "kind": self.kind, "ref": self.ref, "sha256": self.sha256,
                "bytes": self.bytes, "provenance": self.provenance, "role": self.role,
                "status": self.status, "note": self.note}


class Budget:
    """Resource budgets. Hitting one makes the report partial, never silent."""

    def __init__(self, max_events=1000000, max_file_bytes=4 * 1024 ** 3,
                 max_total_bytes=16 * 1024 ** 3, max_line_bytes=64 * 1024 ** 2,
                 max_files=1000, timeout_s=900.0):
        self.max_events = max_events
        self.max_file_bytes = max_file_bytes
        self.max_total_bytes = max_total_bytes
        self.max_line_bytes = max_line_bytes
        self.max_files = max_files
        self.timeout_s = timeout_s
        self.events = 0
        self.total_bytes = 0
        self.files = 0
        self._start = time.monotonic()
        self.exhausted = []

    def _hit(self, reason):
        if reason not in self.exhausted:
            self.exhausted.append(reason)

    def charge_event(self):
        self.events += 1
        if self.events > self.max_events:
            self._hit("max_events (%d) reached; remaining records were not read" % self.max_events)
            return False
        if self.events % 2048 == 0 and time.monotonic() - self._start > self.timeout_s:
            self._hit("timeout (%.0f s) reached; remaining records were not read" % self.timeout_s)
            return False
        return True

    def charge_bytes(self, n):
        self.total_bytes += n
        if self.total_bytes > self.max_total_bytes:
            self._hit("max_total_bytes (%d) reached" % self.max_total_bytes)
            return False
        return True

    def stopped(self):
        return bool(self.exhausted)


class Coverage:
    def __init__(self):
        self.lines_total = 0
        self.records_parsed = 0
        self.blank_lines = 0
        self.corrupted_lines = 0
        self.non_object_records = 0
        self.oversized_lines = 0
        self.duplicate_lines = 0
        self.duplicate_inputs = 0
        self.entry_types = collections.Counter()
        self.ignored_types = collections.Counter()
        self.unknown_types = collections.Counter()
        self.skipped = []
        self.unsupported = []
        self.notes = []
        self.corrupted_refs = []

    def note(self, text):
        if text not in self.notes:
            self.notes.append(text)


class Warnings:
    def __init__(self):
        self._items = collections.OrderedDict()

    def add(self, code, message, count=1):
        key = (code, message)
        if key in self._items:
            self._items[key] += count
        else:
            self._items[key] = count

    def codes(self):
        return [k[0] for k in self._items]

    def to_list(self):
        out = []
        for (code, message), count in self._items.items():
            item = {"code": code, "message": message}
            if count > 1:
                item["count"] = count
            out.append(item)
        return out
