"""Security event log. Events are aggregated so reports stay bounded."""

import collections

from .util import stable_id


class SecurityLog:
    def __init__(self):
        self._agg = collections.OrderedDict()

    def observe(self, kind, where, event_ref, signals):
        """Record instruction-like content found in untrusted trace data (action: ignored)."""
        key = (kind, where)
        item = self._agg.get(key)
        if item is None:
            item = {"kind": kind, "where": where, "count": 0, "refs": [], "signals": set(),
                    "action": "ignored"}
            self._agg[key] = item
        item["count"] += 1
        item["signals"].update(signals)
        if event_ref and len(item["refs"]) < 10:
            item["refs"].append(event_ref)

    def add(self, kind, detail, action, refs=None):
        key = (kind, detail)
        item = self._agg.get(key)
        if item is None:
            item = {"kind": kind, "where": detail, "count": 0, "refs": [], "signals": set(),
                    "action": action}
            self._agg[key] = item
        item["count"] += 1
        for r in refs or []:
            if len(item["refs"]) < 10:
                item["refs"].append(r)

    def kinds(self):
        return [v["kind"] for v in self._agg.values()]

    def to_list(self, evidence_for_ref):
        out = []
        for item in self._agg.values():
            if item["kind"] == "untrusted_instruction_observed":
                detail = ("instruction-like content in %s (%d occurrence(s); heuristic signals: %s). "
                          "Treated as data; no action taken."
                          % (item["where"], item["count"], ", ".join(sorted(item["signals"])) or "none"))
            else:
                detail = item["where"] if item["count"] == 1 else "%s (%d occurrences)" % (item["where"], item["count"])
            evid = [evidence_for_ref(r) for r in item["refs"]]
            out.append({
                "id": stable_id("S-", item["kind"], item["where"]),
                "kind": item["kind"],
                "detail": detail,
                "action": item["action"],
                "evidence": [e for e in evid if e],
            })
        return out
