"""Inefficiency detection. Rules and severity rubric: references/findings.md.

Every finding carries evidence event references. Detection is deterministic
(basis "derived"); heuristic rules say so in `method` and use low or medium
confidence. Detectors look only at metadata and fingerprints unless content
analysis is enabled.
"""

import collections
import re

from .analysis import requests_after_index
from .adapters.base import STATE_UNKNOWN_KINDS
from .util import approx_tokens_from_chars, stable_id

MAX_PER_CATEGORY = 25
MAX_EVIDENCE = 8

DEFAULT_THRESHOLDS = {
    "oversized_result_chars": 50000,
    "large_read_chars": 20000,
    "large_handoff_chars": 20000,
    "repeated_failure_min": 2,
    "loop_min_repeats": 3,
}


def _severity_tokens(low_tokens):
    if low_tokens >= 50000:
        return "high"
    if low_tokens >= 10000:
        return "medium"
    return "low"


def _severity_count(n, medium=5, high=10):
    if n >= high:
        return "high"
    if n >= medium:
        return "medium"
    return "low"


class FindingSink:
    def __init__(self):
        self.items = []
        self.truncated = collections.Counter()
        self._per_cat = collections.Counter()

    def add(self, session, category, title, severity, confidence, conf_basis, method, events, details,
            key):
        self._per_cat[category] += 1
        if self._per_cat[category] > MAX_PER_CATEGORY:
            self.truncated[category] += 1
            return
        self.items.append({
            "id": stable_id("F-", session.id, category, key),
            "category": category,
            "title": title,
            "severity": severity,
            "basis": "derived",
            "method": method,
            "confidence": {"level": confidence, "basis": conf_basis},
            "session": session.id,
            "_events": events[:MAX_EVIDENCE],
            "details": details,
        })


def detect(sessions, fp, thresholds=None, content_analysis=False):
    th = dict(DEFAULT_THRESHOLDS)
    th.update(thresholds or {})
    sink = FindingSink()
    for s in sessions:
        after = requests_after_index(s)
        _duplicate_reads(s, sink, fp, after)
        _repeated_queries(s, sink, fp)
        _repeated_failures(s, sink, fp, th)
        _oversized(s, sink, fp, th, after)
        _large_full_reads(s, sink, fp, th, after)
        _loops(s, sink, fp, th)
        _delegation(s, sink, fp, th, content_analysis)
        _api_errors(s, sink)
    order = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
    sink.items.sort(key=lambda f: (order[f["severity"]], f["category"], f["id"]))
    return sink


def _tool_events(s):
    return [ev for ev in s.events if ev.kind == "tool_call" and ev.tool is not None]


def _duplicate_reads(s, sink, fp, after):
    last_read = {}
    last_write = {}
    unknown_state = 0
    epoch = collections.Counter()
    groups = collections.OrderedDict()
    legit = 0
    changed = 0
    for ev in s.events:
        if ev.kind == "compaction":
            epoch[ev.agent_id] += 1
            continue
        if ev.kind != "tool_call" or ev.tool is None:
            continue
        tc = ev.tool
        if tc.kind == "write":
            if tc.is_error is not True:
                for t in tc.targets_written or ([tc.target_digest] if tc.target_digest else []):
                    last_write[t] = ev.seq
            continue
        if tc.kind in STATE_UNKNOWN_KINDS:
            unknown_state += 1
            continue
        if tc.kind != "read" or not tc.target_digest or tc.is_error is True:
            continue
        key = (ev.agent_id, epoch[ev.agent_id], tc.target_digest, tc.range_key)
        prev = last_read.get(key)
        last_read[key] = (ev, unknown_state)
        if prev is None:
            continue
        pev, p_unknown = prev
        if last_write.get(tc.target_digest, -1) > pev.seq:
            legit += 1
            continue
        if tc.result_digest and pev.tool.result_digest and tc.result_digest != pev.tool.result_digest:
            changed += 1
            continue
        g = groups.setdefault((ev.agent_id, tc.target_digest), {"events": [pev], "repeats": 0, "chars": 0,
                                                                  "uncertain": 0, "identical": 0,
                                                                  "carried": 0, "display": tc.target_display,
                                                                  "full": tc.full_read})
        g["events"].append(ev)
        g["repeats"] += 1
        g["chars"] += tc.result_chars or 0
        g["carried"] += (tc.result_chars or 0) * after.get(ev.seq, 0)
        if unknown_state > p_unknown:
            g["uncertain"] += 1
        if tc.result_digest and tc.result_digest == pev.tool.result_digest:
            g["identical"] += 1
    s.counters["rereads_after_write"] = legit
    s.counters["rereads_with_changed_content"] = changed
    for (agent, target), g in sorted(groups.items(), key=lambda kv: -kv[1]["chars"]):
        toks = approx_tokens_from_chars(g["chars"])
        if g["uncertain"] == g["repeats"]:
            conf, basis = "low", "a shell or unknown-effect tool ran between the reads, so the file may have changed"
        elif g["identical"] == g["repeats"]:
            conf, basis = "high", "same path and range, no intervening write, identical result fingerprint"
        else:
            conf, basis = "medium", "same path and range with no intervening write; result fingerprint unavailable for some reads"
        sink.add(s, "duplicate_read",
                 "File read %d more time(s) without an intervening write" % g["repeats"],
                 _severity_tokens(toks["low"]) if conf != "low" else "low", conf, basis, "rule",
                 g["events"],
                 {"agent": agent, "target_fp": fp.public(target), "target": g["display"],
                  "repeat_reads": g["repeats"], "repeated_result_chars": g["chars"],
                  "repeated_tokens_approx": toks,
                  "carried_tokens_approx": approx_tokens_from_chars(g["carried"]),
                  "carried_note": "approximate tokens the repeated results added to later requests in this agent "
                                  "(as cached or uncached input) before the next compaction",
                  "uncertain_repeats": g["uncertain"], "identical_result_repeats": g["identical"],
                  "full_file_reads": g["full"], "reread_hints_in_trace": s.counters.get("reread_hints", 0)},
                 key=(agent, fp.public(target)))


def _repeated_queries(s, sink, fp):
    last = {}
    writes = 0
    unknown_state = 0
    groups = collections.OrderedDict()
    for ev in _tool_events(s):
        tc = ev.tool
        if tc.kind == "write" and tc.is_error is not True:
            writes += 1
            continue
        if tc.kind not in ("search", "web", "shell", "mcp"):
            continue
        if tc.is_error is True:
            continue
        key = (ev.agent_id, tc.name, tc.input_digest)
        prev = last.get(key)
        cur_unknown = unknown_state
        if tc.kind in STATE_UNKNOWN_KINDS:
            unknown_state += 1
        last[key] = (ev, writes, unknown_state)
        if prev is None:
            continue
        pev, p_writes, p_unknown = prev
        if writes > p_writes:
            continue
        if tc.kind in STATE_UNKNOWN_KINDS and cur_unknown > p_unknown:
            continue
        if tc.result_digest and pev.tool.result_digest and tc.result_digest != pev.tool.result_digest:
            continue
        g = groups.setdefault(key, {"events": [pev], "repeats": 0, "chars": 0, "kind": tc.kind,
                                    "identical": 0})
        g["events"].append(ev)
        g["repeats"] += 1
        g["chars"] += tc.result_chars or 0
        if tc.result_digest and tc.result_digest == pev.tool.result_digest:
            g["identical"] += 1
    for key, g in sorted(groups.items(), key=lambda kv: -kv[1]["chars"]):
        min_repeats = 2 if g["kind"] == "shell" else 1
        if g["repeats"] < min_repeats:
            continue
        toks = approx_tokens_from_chars(g["chars"])
        conf = "high" if g["identical"] == g["repeats"] else "medium"
        sink.add(s, "repeated_query",
                 "Identical %s call repeated %d time(s) with no intervening write" % (key[1], g["repeats"]),
                 _severity_tokens(toks["low"]), conf,
                 "same tool and input fingerprint, no write in between" +
                 ("; identical result fingerprint" if conf == "high" else ""),
                 "rule", g["events"],
                 {"agent": key[0], "tool": key[1], "input_fp": fp.public(key[2]), "repeats": g["repeats"],
                  "repeated_result_chars": g["chars"], "repeated_tokens_approx": toks},
                 key=key[:2] + (fp.public(key[2]),))


def _repeated_failures(s, sink, fp, th):
    fails = collections.OrderedDict()
    streak = collections.defaultdict(list)
    streaks = []
    for ev in _tool_events(s):
        tc = ev.tool
        if not tc.has_result:
            continue
        k = (ev.agent_id, tc.name)
        if tc.is_error is True:
            fails.setdefault((ev.agent_id, tc.name, tc.input_digest), []).append(ev)
            streak[k].append(ev)
        else:
            if len(streak[k]) >= 3:
                streaks.append((k, list(streak[k])))
            streak[k] = []
    for k, evs in streak.items():
        if len(evs) >= 3:
            streaks.append((k, evs))
    identical_keys = set()
    for key, evs in fails.items():
        if len(evs) < th["repeated_failure_min"]:
            continue
        identical_keys.add(key[:2])
        sink.add(s, "repeated_tool_failure",
                 "Identical %s call failed %d times" % (key[1], len(evs)),
                 _severity_count(len(evs)), "high", "same tool and input fingerprint, each result flagged as an error",
                 "rule", evs,
                 {"agent": key[0], "tool": key[1], "input_fp": fp.public(key[2]), "failures": len(evs),
                  "error_sample": None},
                 key=(key[0], key[1], fp.public(key[2])))
    for (agent, name), evs in streaks:
        sink.add(s, "repeated_tool_failure",
                 "%s failed %d times in a row" % (name, len(evs)),
                 _severity_count(len(evs)), "medium", "consecutive error results for the same tool in one agent",
                 "rule", evs,
                 {"agent": agent, "tool": name, "consecutive_failures": len(evs),
                  "distinct_inputs": len({e.tool.input_digest for e in evs})},
                 key=(agent, name, "streak", evs[0].seq))


def _oversized(s, sink, fp, th, after):
    rows = [ev for ev in _tool_events(s) if (ev.tool.result_chars or 0) >= th["oversized_result_chars"]]
    rows.sort(key=lambda e: -(e.tool.result_chars or 0))
    for ev in rows:
        tc = ev.tool
        toks = approx_tokens_from_chars(tc.result_chars)
        sink.add(s, "oversized_tool_result",
                 "%s returned %d characters" % (tc.name, tc.result_chars),
                 _severity_tokens(toks["low"]), "high", "result size measured from the trace",
                 "rule", [ev],
                 {"agent": ev.agent_id, "tool": tc.name, "result_chars": tc.result_chars,
                  "result_tokens_approx": toks, "threshold_chars": th["oversized_result_chars"],
                  "later_requests_in_context": after.get(ev.seq, 0),
                  "target_fp": fp.public(tc.target_digest) if tc.target_digest else None,
                  "target": tc.target_display},
                 key=(ev.agent_id, ev.seq))


def _large_full_reads(s, sink, fp, th, after):
    for ev in _tool_events(s):
        tc = ev.tool
        if tc.kind == "read" and tc.full_read and (tc.result_chars or 0) >= th["large_read_chars"] \
                and (tc.result_chars or 0) < th["oversized_result_chars"]:
            toks = approx_tokens_from_chars(tc.result_chars)
            sink.add(s, "full_file_read_large",
                     "Whole-file read of %d characters without a range" % tc.result_chars,
                     _severity_tokens(toks["low"]), "medium",
                     "read call had no offset or limit; whether a narrower read would have sufficed is not observable",
                     "rule", [ev],
                     {"agent": ev.agent_id, "tool": tc.name, "result_chars": tc.result_chars,
                      "result_tokens_approx": toks, "threshold_chars": th["large_read_chars"],
                      "target_fp": fp.public(tc.target_digest) if tc.target_digest else None,
                      "target": tc.target_display, "later_requests_in_context": after.get(ev.seq, 0)},
                     key=(ev.agent_id, ev.seq))


def _loops(s, sink, fp, th):
    per_agent = collections.defaultdict(list)
    for ev in s.events:
        if ev.kind == "compaction":
            per_agent[ev.agent_id].append(None)
        elif ev.kind == "tool_call" and ev.tool is not None and ev.tool.kind not in ("meta",):
            tc = ev.tool
            per_agent[ev.agent_id].append((ev, (tc.name, tc.input_digest, tc.is_error, tc.result_digest)))
    reps_needed = th["loop_min_repeats"]
    for agent, seq in per_agent.items():
        segments = [[]]
        for item in seq:
            if item is None:
                segments.append([])
            else:
                segments[-1].append(item)
        for segment in segments:
            sigs = [x[1] for x in segment]
            n = len(sigs)
            i = 0
            while i < n:
                found = False
                for k in (1, 2, 3):
                    if i + k * reps_needed > n:
                        continue
                    block = sigs[i:i + k]
                    if k == 1 and segment[i][0].tool.kind == "read":
                        continue
                    reps = 1
                    while i + (reps + 1) * k <= n and sigs[i + reps * k:i + (reps + 1) * k] == block:
                        reps += 1
                    if reps >= reps_needed:
                        evs = [segment[j][0] for j in range(i, i + reps * k)]
                        names = [b[0] for b in block]
                        sink.add(s, "loop",
                                 "Cycle of %d call(s) repeated %d times with identical outcomes" % (k, reps),
                                 _severity_count(reps), "medium",
                                 "identical tool, input fingerprint, error flag and result fingerprint in every "
                                 "repetition, so no observable state change between cycles",
                                 "heuristic", evs,
                                 {"agent": agent, "cycle_length": k, "repetitions": reps, "tools": names,
                                  "errors_in_cycle": sum(1 for b in block if b[2] is True)},
                                 key=(agent, evs[0].seq, k))
                        i += reps * k
                        found = True
                        break
                if not found:
                    i += 1


_WORD = re.compile(r"[A-Za-z0-9_]{3,}")


def _shingles(text):
    words = _WORD.findall((text or "").lower())
    return {" ".join(words[i:i + 3]) for i in range(max(0, len(words) - 2))}


def _delegation(s, sink, fp, th, content_analysis):
    seen = collections.OrderedDict()
    samples = []
    for ev in _tool_events(s):
        tc = ev.tool
        if tc.kind != "delegate":
            continue
        if tc.prompt_digest:
            seen.setdefault(tc.prompt_digest, []).append(ev)
        if (tc.prompt_chars or 0) >= th["large_handoff_chars"] or (tc.result_chars or 0) >= th["large_handoff_chars"]:
            big = max(tc.prompt_chars or 0, tc.result_chars or 0)
            toks = approx_tokens_from_chars(big)
            sink.add(s, "large_handoff",
                     "Delegation with a %d-character %s" % (big, "prompt" if (tc.prompt_chars or 0) >= (tc.result_chars or 0) else "result"),
                     _severity_tokens(toks["low"]), "high", "sizes measured from the delegation call and its result",
                     "rule", [ev],
                     {"agent": ev.agent_id, "prompt_chars": tc.prompt_chars, "handoff_chars": tc.result_chars,
                      "threshold_chars": th["large_handoff_chars"], "subagent": tc.delegate_agent},
                     key=(ev.agent_id, ev.seq))
        if content_analysis and tc.text_sample:
            samples.append((ev, _shingles(tc.text_sample)))
    for digest, evs in seen.items():
        if len(evs) >= 2:
            sink.add(s, "duplicate_subagent_task",
                     "Identical delegation prompt sent %d times" % len(evs),
                     "medium" if len(evs) < 4 else "high", "high",
                     "identical prompt fingerprint (metadata mode compares fingerprints only)", "rule", evs,
                     {"prompt_fp": fp.public(digest), "delegations": len(evs),
                      "subagents": [e.tool.delegate_agent for e in evs]},
                     key=("exact", fp.public(digest)))
    if content_analysis:
        for i in range(len(samples)):
            for j in range(i + 1, len(samples)):
                a, sa = samples[i]
                b, sb = samples[j]
                if a.tool.prompt_digest == b.tool.prompt_digest or not sa or not sb:
                    continue
                jac = len(sa & sb) / float(len(sa | sb))
                if jac >= 0.8:
                    sink.add(s, "duplicate_subagent_task",
                             "Near-duplicate delegation prompts (similarity %.2f)" % jac,
                             "low", "low", "word-shingle Jaccard similarity >= 0.80 (content analysis heuristic)",
                             "heuristic", [a, b], {"similarity": round(jac, 3)},
                             key=("similar", a.seq, b.seq))


def _api_errors(s, sink):
    errs = [ev for ev in s.events if ev.kind == "api_error"]
    if not errs:
        return
    rejected = [ev for ev in errs if (ev.info or {}).get("rate_limit_status") == "rejected" or (ev.info or {}).get("status") == 429]
    title = "%d API error(s) observed" % len(errs)
    if rejected:
        title += ", %d rate-limit rejection(s)" % len(rejected)
    sink.add(s, "api_errors", title, "info", "high", "error records written by the agent", "rule",
             (rejected or errs), {"api_errors": len(errs), "rate_limit_rejections": len(rejected)},
             key=("api", len(errs)))


def cache_findings(sessions, cache, sink):
    by_session = collections.defaultdict(list)
    for x in cache.get("likely_expiries", []):
        by_session[x["session"]].append(x)
    sess = {s.id: s for s in sessions}
    for sid, rows in by_session.items():
        s = sess.get(sid)
        if s is None:
            continue
        refs = {e.ref(): e for e in s.events}
        evs = [refs[r["event"]] for r in rows if r["event"] in refs]
        tokens = sum(r["rebuilt_tokens"] for r in rows)
        sink.add(s, "cache_expiry",
                 "Prompt cache likely expired after %d idle gap(s); %d tokens re-written" % (len(rows), tokens),
                 _severity_tokens(tokens), "medium",
                 "request after a gap longer than the assumed cache TTL wrote or re-sent most of the previous prompt "
                 "instead of reading it from cache (inferred)", "heuristic", evs,
                 {"gaps": len(rows), "rebuilt_tokens": tokens,
                  "ttl_assumed_s": sorted({r["ttl_assumed_s"] for r in rows})},
                 key=("expiry",))
