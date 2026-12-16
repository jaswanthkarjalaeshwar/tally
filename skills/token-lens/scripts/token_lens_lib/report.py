"""Report envelope, evidence registry and advisory next actions."""

import collections
import os
import platform
import sys

from . import SCHEMA_NAME, SCHEMA_VERSION, TOOL_NAME, __version__
from .sanitize import excerpt
from .util import iso, sha256_hex, stable_id


class EvidenceRegistry:
    def __init__(self, inputs, content_analysis=False):
        self.inputs = {inp.id: inp for inp in inputs}
        self.content_analysis = content_analysis
        self.items = collections.OrderedDict()

    def _base(self, ref, input_id, loc):
        inp = self.inputs.get(input_id)
        return {
            "id": stable_id("E-", ref),
            "kind": "event",
            "source": {"path": inp.ref if inp else None, "event": ref},
            "lines": [loc] if isinstance(loc, int) else [],
            "excerpt": None,
            "sha256": None,
        }

    def event(self, ev):
        ref = ev.ref()
        if ref in self.items:
            return self.items[ref]["id"]
        item = self._base(ref, ev.input_id, ev.loc)
        details = {"event_kind": ev.kind, "agent": ev.agent_id, "timestamp": iso(ev.ts)}
        if ev.tool is not None:
            tc = ev.tool
            details.update({"tool": tc.name, "tool_kind": tc.kind, "input_chars": tc.input_chars,
                            "result_chars": tc.result_chars, "is_error": tc.is_error})
            if tc.result_loc is not None and tc.result_input_id:
                details["result_event"] = ("%s:L%d" % (tc.result_input_id, tc.result_loc)
                                           if isinstance(tc.result_loc, int) else "%s:%s" % (tc.result_input_id, tc.result_loc))
            if self.content_analysis:
                sample = tc.error_sample if tc.is_error and tc.error_sample else tc.text_sample
                if sample:
                    item["excerpt"] = excerpt(sample)
        if ev.usage is not None:
            details["prompt_tokens"] = ev.usage.prompt_total()
            details["output_tokens"] = ev.usage.output_total
            details["model"] = ev.model
        item["details"] = details
        self.items[ref] = item
        return item["id"]

    def ref(self, ref):
        if not ref:
            return None
        if ref in self.items:
            return self.items[ref]["id"]
        input_id, _, loc = ref.partition(":")
        line = int(loc[1:]) if loc.startswith("L") and loc[1:].isdigit() else loc
        item = self._base(ref, input_id, line)
        item["details"] = {"event_kind": "reference"}
        self.items[ref] = item
        return item["id"]

    def to_list(self):
        return sorted(self.items.values(), key=lambda e: e["id"])


ADVICE = {
    "duplicate_read": ("Avoid re-reading unchanged files: rely on the earlier read while it is still in context, "
                       "or read only the range you need.",
                       "Repeated reads with no intervening write add the same content to the context again."),
    "repeated_query": ("Reuse the result of an identical search or command instead of running it again when "
                       "nothing changed in between.",
                       "Identical calls with identical inputs and no intervening write returned the same data."),
    "repeated_tool_failure": ("Stop retrying an identical failing call; read the error and change the input, "
                              "the tool or the approach.",
                              "The same call failed repeatedly with the same input."),
    "oversized_tool_result": ("Narrow tool output before it reaches the model (filters, head or limit options, "
                              "targeted search, summaries).",
                              "Large results stay in the context for every later request until compaction."),
    "full_file_read_large": ("Read large files by range or search for the relevant section first.",
                             "Whole-file reads of large files add many tokens that later requests carry."),
    "loop": ("Add a stopping rule: after two identical outcomes, change strategy or ask for help instead of "
             "repeating the same calls.",
             "A cycle of identical calls produced identical outcomes with no observable state change."),
    "duplicate_subagent_task": ("Deduplicate delegated tasks and reuse an earlier subagent's result.",
                                "Identical delegation prompts start separate subagents that redo the same work."),
    "large_handoff": ("Shorten delegation prompts to what the subagent needs and ask subagents for concise results.",
                      "Large handoffs are paid as input by the receiving agent, often more than once."),
    "cache_expiry": ("Keep long sessions active within the provider's cache lifetime, or use a longer cache "
                     "lifetime where the provider offers one, when work pauses between steps.",
                     "Requests after idle gaps re-wrote or re-sent most of the previous prompt."),
    "api_errors": ("Review API errors and rate-limit rejections; pace parallel work or schedule long jobs "
                   "differently if rejections recur.",
                   "Errors and rejections were recorded in the trace."),
}


def next_actions(findings):
    by_cat = collections.OrderedDict()
    for f in findings:
        by_cat.setdefault(f["category"], []).append(f["id"])
    out = []
    for cat, ids in by_cat.items():
        if cat not in ADVICE:
            continue
        text, why = ADVICE[cat]
        out.append({
            "id": stable_id("A-", cat),
            "kind": "advisory",
            "text": text,
            "rationale": "%s Evidence: %s." % (why, ", ".join(ids[:6]) + (" and %d more" % (len(ids) - 6) if len(ids) > 6 else "")),
            "requires_authorization": False,
            "findings": ids,
        })
    return out


def capabilities():
    avail = ["python", "filesystem_read"]
    unavail = []
    try:
        import sqlite3  # noqa: F401
        avail.append("sqlite3")
    except ImportError:
        unavail.append({"capability": "sqlite3", "effect": "OpenCode databases cannot be read"})
    unavail.append({"capability": "network", "effect": "not used; TokenLens is offline by design"})
    return {
        "python": platform.python_version(),
        "python_ok": sys.version_info >= (3, 10),
        "platform": sys.platform,
        "available": avail,
        "unavailable": unavail,
        "mode": "standard" if "sqlite3" in avail else "restricted",
    }


def envelope(command, deterministic, started, finished, elapsed_ms, run_seed, scope, inputs, status_state,
             reasons, caps, limitations):
    if deterministic:
        epoch = float(os.environ.get("SOURCE_DATE_EPOCH", "0") or 0)
        started = finished = epoch
        elapsed_ms = None
    return {
        "schema": SCHEMA_NAME,
        "schema_version": SCHEMA_VERSION,
        "tool": {"name": TOOL_NAME, "version": __version__},
        "run": {"id": "run-" + sha256_hex(run_seed)[:16] if deterministic else "run-" + sha256_hex(
            "%s%s" % (run_seed, os.urandom(8).hex()))[:16],
                "started_at": iso(started), "finished_at": iso(finished), "deterministic": bool(deterministic)},
        "status": {"state": status_state, "reasons": reasons},
        "execution": {"mode": caps["mode"],
                      "capabilities": {"available": caps["available"],
                                       "unavailable": [u["capability"] for u in caps["unavailable"]]},
                      "limitations": limitations},
        "scope": dict(scope, command=command),
        "inputs": inputs,
        "summary": {},
        "findings": [],
        "evidence": [],
        "coverage": {"analyzed": [], "skipped": [], "unsupported": [], "notes": []},
        "unresolved_questions": [],
        "warnings": [],
        "security_events": [],
        "resources": {"elapsed_ms": elapsed_ms, "files_read": 0, "bytes_read": 0, "events_read": 0},
        "next_actions": [],
    }
