"""Regression tests for the independent review of 2026-12-16 (docs/review/independent-review-2026-12-16.md).

Each test reproduces a reviewed defect with hand-computed expectations. Secret-like strings are
assembled at runtime.
"""

import json
import os
import re
import shutil
import tempfile
import unittest
from unittest import mock

from tests import helpers as h
from token_lens_lib import sanitize


def cx(ts, typ, payload, **extra):
    row = {"timestamp": ts, "type": typ, "payload": payload}
    row.update(extra)
    return row


def tc(ts, tot, last=None):
    keys = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens")
    info = {"total_token_usage": dict(zip(keys, tot)) if isinstance(tot, tuple) else tot}
    if last is not None:
        info["last_token_usage"] = dict(zip(keys, last))
    return cx(ts, "event_msg", {"type": "token_count", "info": info})


def codex_head(sid, model="gpt-5.6-luna"):
    return [cx("2026-12-08T10:00:00Z", "session_meta", {"id": sid, "cwd": "/w"}),
            cx("2026-12-08T10:00:01Z", "turn_context", {"turn_id": "t1", "model": model})]


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="tl-rev-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def rollout(self, rows, sid="77777777-0000-4000-8000-000000000001", sub=""):
        d = os.path.join(self.tmp, sub) if sub else self.tmp
        path = os.path.join(d, "rollout-2026-12-08T10-00-00-%s.jsonl" % sid)
        h.write_jsonl(path, rows)
        return path


# ---------------------------------------------------------------- H1

GLUED_GH = "gh" + "p_" + "a" * 36
AWS_ID = "AK" + "IA" + "ABCDEFGHIJKLMNOP"
CASES = [
    ("DB_" + "PASSWORD=" + "hunter2hunter2", "hunter2hunter2"),
    ("MY_API" + "_KEY=" + "abcdef1234567890", "abcdef1234567890"),
    ("export AWS_SECRET" + "_ACCESS_KEY=" + "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "wJalrXUtnFEMI"),
    ("PG" + "PASSWORD=" + "s3cretpass psql -h db", "s3cretpass"),
    ("--pass" + "word " + "hunter2hunter2", "hunter2hunter2"),
    ("mysql -u root -p" + "hunter2hunter2", "hunter2hunter2"),
    ("Authorization: Basic " + "dXNlcjpwYXNzd29yZDEyMw==", "dXNlcjpwYXNzd29yZDEyMw"),
    ("id" + AWS_ID, AWS_ID),
    ("sub" + GLUED_GH, GLUED_GH),
    ('{"password": "' + "correcthorsebattery" + '"}', "correcthorsebattery"),
    ("SECRET_KEY=" + "zxcvbnmasdfgh", "zxcvbnmasdfgh"),
]


class H1Redaction(Tmp):
    def test_assignment_flag_basic_and_glued_secrets(self):
        for text, value in CASES:
            out = sanitize.excerpt(text)["text"]
            self.assertNotIn(value, out, text)
            self.assertIn("[REDACTED:", out, text)
            self.assertNotIn(value, sanitize.safe_label(text, 200), text)

    def test_content_mode_excerpt_of_shell_assignment(self):
        secret = "s3cret" + "pass99"
        rows = [
            {"type": "assistant", "uuid": "a1", "sessionId": "s-h1", "timestamp": "2026-12-08T10:00:00Z",
             "requestId": "r1", "message": {"id": "m1", "model": "claude-opus-5-5", "role": "assistant",
                                            "content": [{"type": "tool_use", "id": "t1", "name": "Bash",
                                                         "input": {"command": "PGPASSWORD=" + secret + " pg_dump -h db app"}}],
                                            "usage": {"input_tokens": 1, "output_tokens": 1}}},
            {"type": "user", "uuid": "u1", "sessionId": "s-h1", "timestamp": "2026-12-08T10:00:01Z",
             "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1",
                                                      "content": "x" * 80000}]}},
        ]
        path = os.path.join(self.tmp, "h1.jsonl")
        h.write_jsonl(path, rows)
        for fmt in (["--format", "json"], ["--detail", "full"]):
            code, out, err = h.run_cli(["analyze", path, "--content-analysis"] + fmt)
            self.assertEqual(code, 0, err)
            self.assertNotIn(secret, out)

    def test_glued_token_in_subagent_id_default_mode(self):
        evil = "sub‮" + GLUED_GH
        rows = [
            {"type": "assistant", "uuid": "a1", "sessionId": "s-h1c", "timestamp": "2026-12-08T10:00:00Z",
             "requestId": "r1", "message": {"id": "m1", "model": "claude-opus-5-5", "role": "assistant",
                                            "content": [{"type": "tool_use", "id": "t1", "name": "Agent",
                                                         "input": {"prompt": "do it", "subagent_type": "x"}}],
                                            "usage": {"input_tokens": 1, "output_tokens": 1}}},
            {"type": "user", "uuid": "u1", "sessionId": "s-h1c", "timestamp": "2026-12-08T10:00:05Z",
             "toolUseResult": {"agentId": evil},
             "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}},
        ]
        path = os.path.join(self.tmp, "h1c.jsonl")
        h.write_jsonl(path, rows)
        code, out, err = h.run_cli(["analyze", path, "--format", "json"])
        self.assertEqual(code, 0, err)
        self.assertNotIn(GLUED_GH, out)
        self.assertNotIn("a" * 36, out)


# ---------------------------------------------------------------- M1 to M4

class CodexAccounting(Tmp):
    def test_m1_missing_cumulative_fields_stay_unknown(self):
        rows = codex_head("77777777-0000-4000-8000-0000000000m1") + [
            tc("2026-12-08T10:00:05Z", {"input_tokens": 1000, "output_tokens": 100}),
            tc("2026-12-08T10:00:09Z", {"input_tokens": 1500, "output_tokens": 150}),
        ]
        code, rep, err = h.run_json(["analyze", self.rollout(rows, "77777777-0000-4000-8000-0000000000m1")])
        self.assertEqual(code, 0, err)
        t = rep["usage"]["totals"]
        self.assertIsNone(t["cache_read"])
        self.assertIsNone(t["reasoning"])
        self.assertEqual(t["input_uncached"], 1500)
        self.assertEqual(t["output_total"], 150)
        self.assertEqual(t["unknown_fields"].get("cache_read"), 2)
        self.assertEqual(t["unknown_fields"].get("reasoning"), 2)

    def test_m2_long_context_not_applied_to_lumped_deltas(self):
        rows = codex_head("77777777-0000-4000-8000-0000000000m2") + [
            tc("2026-12-08T10:00:05Z", (150000, 0, 500, 0), (150000, 0, 500, 0)),
            tc("2026-12-08T10:00:30Z", (450000, 0, 1500, 0), (150000, 0, 500, 0)),
        ]
        code, rep, err = h.run_json(["analyze", self.rollout(rows, "77777777-0000-4000-8000-0000000000m2")])
        self.assertEqual(code, 0, err)
        est = rep["cost"]["estimate"]
        self.assertAlmostEqual(est["total_usd"], (450000 * 0.20 + 1500 * 1.20) / 1e6, places=12)
        self.assertAlmostEqual(est["total_usd_high"], (150000 * 0.20 + 500 * 1.20 + 300000 * 0.40 + 1000 * 1.80) / 1e6,
                               places=12)
        self.assertNotIn("long_context", est["modifiers_applied"])
        self.assertIn("long_context_unresolved", {w["code"] for w in rep["warnings"]})

    def test_m3_partial_records_fall_back_to_cumulative(self):
        rows = codex_head("77777777-0000-4000-8000-0000000000m3") + [
            tc("2026-12-08T10:00:05Z", (1000, 0, 100, 0), (1000, 0, 100, 0)),
            cx("2026-12-08T10:00:09Z", "token_usage_record", {
                "response_id": "resp_b", "turn_id": "t1",
                "usage": {"input_tokens": 500, "cached_input_tokens": 0, "output_tokens": 50,
                          "reasoning_output_tokens": 0, "total_tokens": 550}}),
            tc("2026-12-08T10:00:09Z", (1500, 0, 150, 0), (500, 0, 50, 0)),
        ]
        code, rep, err = h.run_json(["analyze", self.rollout(rows, "77777777-0000-4000-8000-0000000000m3")])
        self.assertEqual(code, 0, err)
        self.assertEqual(rep["usage"]["totals"]["input_uncached"], 1500)
        self.assertEqual(rep["usage"]["totals"]["output_total"], 150)
        self.assertEqual(rep["status"]["state"], "partial")
        self.assertEqual(rep["accounting"]["sessions"][0]["method"], "cumulative_total_token_usage")
        self.assertIn("records_incomplete", {w["code"] for w in rep["warnings"]})

    def test_l1_single_field_dip_is_not_a_reset(self):
        rows = codex_head("77777777-0000-4000-8000-0000000000l1") + [
            tc("2026-12-08T10:00:05Z", (1000, 800, 100, 0)),
            tc("2026-12-08T10:00:09Z", (1500, 790, 150, 0)),
        ]
        code, rep, err = h.run_json(["analyze", self.rollout(rows, "77777777-0000-4000-8000-0000000000l1")])
        t = rep["usage"]["totals"]
        self.assertEqual(t["input_uncached"] + t["cache_read"], 1500)
        self.assertEqual(t["output_total"], 150)
        self.assertIn("cumulative_field_dip", {w["code"] for w in rep["warnings"]})

    def test_l3_no_match_exit_code_is_not_an_error(self):
        rows = codex_head("77777777-0000-4000-8000-0000000000l3") + [
            cx("2026-12-08T10:00:05Z", "response_item", {"type": "function_call", "name": "shell", "call_id": "c1",
                                                         "arguments": json.dumps({"command": ["bash", "-lc", "rg TODO src"]})}),
            cx("2026-12-08T10:00:06Z", "response_item", {"type": "function_call_output", "call_id": "c1",
                                                         "output": "Exit code: 1\nWall time: 0.1 seconds\nOutput:\n"}),
            cx("2026-12-08T10:00:07Z", "response_item", {"type": "function_call", "name": "shell", "call_id": "c2",
                                                         "arguments": json.dumps({"command": ["bash", "-lc", "rg TODO src"]})}),
            cx("2026-12-08T10:00:08Z", "response_item", {"type": "function_call_output", "call_id": "c2",
                                                         "output": "Exit code: 2\nOutput:\nrg: src: No such file"}),
        ]
        code, rep, err = h.run_json(["analyze", self.rollout(rows, "77777777-0000-4000-8000-0000000000l3")])
        self.assertEqual(rep["tools"]["errors"], 1)


class M4UnknownCounts(Tmp):
    def test_unknown_counts_make_estimate_incomplete(self):
        rows = [
            {"type": "assistant", "uuid": "a1", "sessionId": "s-m4", "timestamp": "2026-12-08T10:00:00Z",
             "requestId": "r1", "message": {"id": "m1", "model": "claude-opus-5-5", "role": "assistant",
                                            "content": [{"type": "text", "text": "x"}], "usage": {"output_tokens": 50}}},
            {"type": "assistant", "uuid": "a2", "sessionId": "s-m4", "timestamp": "2026-12-08T10:00:05Z",
             "requestId": "r2", "message": {"id": "m2", "model": "claude-opus-5-5", "role": "assistant",
                                            "content": [{"type": "text", "text": "y"}],
                                            "usage": {"input_tokens": 100, "output_tokens": 10,
                                                      "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}}},
        ]
        path = os.path.join(self.tmp, "m4.jsonl")
        h.write_jsonl(path, rows)
        code, rep, err = h.run_json(["analyze", path])
        est = rep["cost"]["estimate"]
        self.assertFalse(est["complete"])
        self.assertTrue(est["lower_bound"])
        self.assertIn("unknown_token_counts", {w["code"] for w in rep["warnings"]})
        code, md, err = h.run_cli(["analyze", path])
        self.assertIn("| Input, uncached | 100 (1 record unknown) |", md)


# ---------------------------------------------------------------- M5, resumed and interrupted sessions

class InputsAndResume(Tmp):
    def test_m5_same_path_twice_and_identical_copy(self):
        code, single, _ = h.run_json(["analyze", h.CX_RECORDS])
        os.makedirs(os.path.join(self.tmp, "copy"))
        copy = os.path.join(self.tmp, "copy", os.path.basename(h.CX_RECORDS))
        shutil.copy(h.CX_RECORDS, copy)
        for args in ([h.CX_RECORDS, h.CX_RECORDS], [h.CX_RECORDS, copy]):
            code, rep, err = h.run_json(["analyze"] + args)
            self.assertEqual(code, 0, err)
            self.assertEqual(rep["tools"]["calls"], single["tools"]["calls"])
            self.assertEqual(rep["tools"]["retries"], single["tools"]["retries"])
            self.assertEqual(len(rep["findings"]), len(single["findings"]))
            self.assertEqual(rep["usage"]["totals"]["processed_total"], single["usage"]["totals"]["processed_total"])
            self.assertEqual(len(rep["coverage"]["skipped"]), 1)
            self.assertIn("duplicate_input", {w["code"] for w in rep["warnings"]})

    def test_m5_replayed_copy_does_not_double_tool_calls(self):
        code, single, _ = h.run_json(["analyze", h.CX_RECORDS])
        with open(h.CX_RECORDS, encoding="utf-8") as fh:
            text = fh.read()
        extra = json.dumps(cx("2026-12-02T09:01:00.000Z", "event_msg", {"type": "task_started", "turn_id": "turn-2"}))
        os.makedirs(os.path.join(self.tmp, "fork"))
        fork = os.path.join(self.tmp, "fork", os.path.basename(h.CX_RECORDS))
        with open(fork, "w", encoding="utf-8") as fh:
            fh.write(text + extra + "\n")
        code, rep, err = h.run_json(["analyze", h.CX_RECORDS, fork])
        self.assertEqual(rep["tools"]["calls"], single["tools"]["calls"])
        self.assertEqual(rep["usage"]["totals"]["processed_total"], single["usage"]["totals"]["processed_total"])
        self.assertEqual(len([f for f in rep["findings"] if f["category"] == "duplicate_read"]), 1)

    def _resumed(self, keep_uuids):
        with open(h.CC_MAIN, encoding="utf-8") as fh:
            rows = [json.loads(x) for x in fh if x.strip()]
        new_sid = "88888888-8888-4888-8888-888888888888"
        copied = []
        for r in rows:
            r = dict(r)
            if not keep_uuids:
                r["uuid"] = "resumed-" + r["uuid"]
            copied.append(r)
        copied.append({"type": "assistant", "uuid": "resumed-new", "sessionId": new_sid, "timestamp": "2026-12-01T11:00:00Z",
                       "requestId": "req_Z", "message": {"id": "msg_Z", "model": "claude-opus-5-5", "role": "assistant",
                                                         "content": [{"type": "text", "text": "continued"}],
                                                         "usage": {"input_tokens": 7, "output_tokens": 3,
                                                                   "cache_read_input_tokens": 0,
                                                                   "cache_creation_input_tokens": 0}}})
        d = os.path.join(self.tmp, "resume-%s" % keep_uuids)
        a = os.path.join(d, os.path.basename(h.CC_MAIN))
        os.makedirs(d)
        shutil.copy(h.CC_MAIN, a)
        b = os.path.join(d, new_sid + ".jsonl")
        h.write_jsonl(b, copied)
        return a, b

    def test_resumed_session_copies_counted_once(self):
        for keep in (True, False):
            a, b = self._resumed(keep)
            code, rep, err = h.run_json(["analyze", a, b, "--no-subagents"])
            self.assertEqual(code, 0, err)
            t = rep["usage"]["totals"]
            self.assertEqual(t["records"], 10)
            self.assertEqual(t["input_uncached"], 205 + 7)
            self.assertEqual(t["output_total"], 650 + 3)
            self.assertEqual(t["cache_read"], 23800)
            self.assertEqual(rep["tools"]["calls"], 7)
            if keep:
                self.assertGreater(rep["coverage"]["duplicate_lines"], 0)
            else:
                self.assertGreater(sum(s["duplicates_across_inputs"] for s in rep["accounting"]["sessions"]), 0)

    def test_interrupted_final_line(self):
        with open(h.CC_MAIN, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        cut = lines[:-2] + [lines[-2][: len(lines[-2]) // 2]]
        path = os.path.join(self.tmp, "11111111-1111-4111-8111-111111111111.jsonl")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(cut))
        code, rep, err = h.run_json(["analyze", path, "--no-subagents"])
        self.assertEqual(code, 0, err)
        self.assertEqual(rep["status"]["state"], "partial")
        self.assertEqual(rep["coverage"]["corrupted_lines"], 1)
        self.assertEqual(rep["usage"]["totals"]["input_uncached"], 205)

    def test_l2_lines_with_and_without_request_id(self):
        base = {"type": "assistant", "sessionId": "s-l2", "timestamp": "2026-12-08T10:00:00Z"}
        usage = {"input_tokens": 1000, "output_tokens": 10, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
        r1 = dict(base, uuid="x1", requestId="req_H1",
                  message={"id": "msg_H1", "model": "claude-opus-5-5", "content": [{"type": "text", "text": "a"}], "usage": usage})
        r2 = dict(base, uuid="x2",
                  message={"id": "msg_H1", "model": "claude-opus-5-5", "content": [{"type": "text", "text": "b"}], "usage": usage})
        path = os.path.join(self.tmp, "l2.jsonl")
        h.write_jsonl(path, [r1, r2])
        code, rep, err = h.run_json(["analyze", path])
        self.assertEqual(rep["usage"]["totals"]["records"], 1)
        self.assertEqual(rep["usage"]["totals"]["input_uncached"], 1000)


class LowFindings(Tmp):
    def test_l6_refused_path_is_not_opened_by_compare(self):
        d = os.path.join(self.tmp, ".ssh")
        os.makedirs(d)
        bad = os.path.join(d, "report.json")
        with open(bad, "w", encoding="utf-8") as fh:
            fh.write('{"schema": "token-lens.report"}')
        calls = []
        from token_lens_lib import extra_commands
        real = extra_commands._is_json_doc
        with mock.patch.object(extra_commands, "_is_json_doc", side_effect=lambda p: calls.append(p) or real(p)):
            code, out, err = h.run_cli(["compare", bad, h.CX_RECORDS, "--format", "json"])
        self.assertEqual(code, 3)
        self.assertEqual(calls, [])

    def test_l10_tool_waits_reported_separately(self):
        rows = [
            {"type": "user", "uuid": "p", "sessionId": "s-l10", "timestamp": "2026-12-08T10:00:00Z",
             "message": {"role": "user", "content": "run the suite"}},
            {"type": "assistant", "uuid": "a1", "sessionId": "s-l10", "timestamp": "2026-12-08T10:00:05Z", "requestId": "r1",
             "message": {"id": "m1", "model": "claude-opus-5-5", "content": [{"type": "tool_use", "id": "t1", "name": "Bash",
                                                                             "input": {"command": "make test"}}],
                         "usage": {"input_tokens": 1, "output_tokens": 1}}},
            {"type": "user", "uuid": "r", "sessionId": "s-l10", "timestamp": "2026-12-08T10:10:05Z",
             "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}},
            {"type": "assistant", "uuid": "a2", "sessionId": "s-l10", "timestamp": "2026-12-08T10:10:10Z", "requestId": "r2",
             "message": {"id": "m2", "model": "claude-opus-5-5", "content": [{"type": "text", "text": "done"}],
                         "usage": {"input_tokens": 1, "output_tokens": 1}, "stop_reason": "end_turn"}},
        ]
        path = os.path.join(self.tmp, "l10.jsonl")
        h.write_jsonl(path, rows)
        code, rep, err = h.run_json(["analyze", path])
        o = rep["durations"]["overall"]
        self.assertEqual(o["active_s"], 10.0)
        self.assertEqual(o["tool_wait_s"], 600.0)
        self.assertEqual(o["active_including_tool_waits_s"], 610.0)


class JunctionEscape(Tmp):
    def test_subagents_junction_outside_session_is_refused(self):
        if os.name != "nt":
            self.skipTest("directory junctions are Windows-only; POSIX symlink test covers this")
        try:
            import _winapi
        except ImportError:
            self.skipTest("_winapi unavailable")
        sid = "99999999-9999-4999-8999-999999999999"
        sess = os.path.join(self.tmp, "proj")
        os.makedirs(os.path.join(sess, sid))
        shutil.copy(h.CC_MAIN, os.path.join(sess, sid + ".jsonl"))
        outside = os.path.join(self.tmp, "outside")
        os.makedirs(outside)
        shutil.copy(os.path.join(os.path.dirname(h.CC_MAIN), h.CC_SID, "subagents", "agent-a1b2c3.jsonl"), outside)
        try:
            _winapi.CreateJunction(outside, os.path.join(sess, sid, "subagents"))
        except OSError:
            self.skipTest("junction creation failed")
        code, rep, err = h.run_json(["analyze", os.path.join(sess, sid + ".jsonl")])
        self.assertEqual(code, 0, err)
        self.assertIn("boundary_refused", [e["kind"] for e in rep["security_events"]])
        self.assertEqual(rep["usage"]["totals"]["records"], 9)


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------- R-H1 (re-verification)

PW = "hunter2" + "hunter2"
OPENAI_GLUED = "sub" + "sk-" + "proj-" + "Ab3dEf6hIj9kLm2nOp5qRs8tUv1wXy4z" + "Q7r0S3t6"
AZURE_KEY = "Zm9vYmFy" + "c2VjcmV0a2V5" + "ZXhhbXBsZQ" + "+/abcd==" 
R_CASES = [
    ("curl -u admin:" + PW + " https://api.example.invalid/dump", PW),
    ("curl --user admin:" + PW + " https://x.invalid", PW),
    ("curl -X POST -d '{\\\"pass" + "word\\\": \\\"s3cretpass77\\\"}' https://api.example.invalid/login", "s3cretpass77"),
    ('{\\"api_' + 'key\\": \\"abcdef1234567890\\"}', "abcdef1234567890"),
    ("<pass" + "word>" + PW + "</password>", PW),
    ('{"pass' + 'word" => "' + PW + '"}', PW),
    ("DefaultEndpointsProtocol=https;AccountName=acct;Account" + "Key=" + AZURE_KEY + ";EndpointSuffix=core.windows.net", AZURE_KEY),
    ("Endpoint=sb://ns.servicebus.windows.net/;SharedAccessKeyName=root;SharedAccess" + "Key=" + AZURE_KEY, AZURE_KEY),
    ("Server=db;User Id=sa;Pass" + "word=" + PW + ";", PW),
    ("--client-" + "secret " + PW, PW),
    ("sshpass -p " + PW + " ssh admin@host", PW),
    ("pwd=" + "abc12", "abc12"),
    ('pass' + 'word: "correct horse battery staple"', "battery staple"),
    ("https://admin:" + PW + "@db.example.invalid/x", PW),
    (OPENAI_GLUED, "Ab3dEf6hIj9kLm2nOp5qRs8tUv1wXy4z"),
]
KEEP = ["uses basic operations only", "author=someone", "max_tokens=4096", "--max-tokens 4096",
        "input_tokens: 1234567", "git push -u origin main"]


class RH1Redaction(Tmp):
    def test_reviewer_shapes_are_redacted(self):
        for text, value in R_CASES:
            out = sanitize.excerpt(text)["text"]
            self.assertNotIn(value, out, text)

    def test_false_positives_reduced(self):
        for text in KEEP:
            self.assertEqual(sanitize.redact(text)[0], text)

    def test_structured_inputs_redacted_by_key_name(self):
        obj = {"headers": {"Authorization": "Bearer " + "x" * 30, "Cookie": "sid=" + "abc123def456"},
               "env": {"DB_PASS" + "WORD": "h2", "MY_API" + "_KEY": "k" * 20, "PWD": "/home/u"},
               "max_tokens": 4096, "note": 'echo {"sec' + 'ret": "abcd1234"}',
               "content": '{"api_' + 'key": "abcdef1234567890"}'}
        red = sanitize.redact_structure(obj)
        blob = json.dumps(red)
        for v in ("x" * 30, "abc123def456", "k" * 20, "abcd1234", "abcdef1234567890"):
            self.assertNotIn(v, blob)
        self.assertEqual(red["max_tokens"], 4096)
        self.assertEqual(red["env"]["DB_PASSWORD"], "[REDACTED]")

    def test_risky_identifiers_are_hashed(self):
        out = sanitize.identifier(OPENAI_GLUED)
        self.assertTrue(out.startswith("hash:"), out)
        self.assertTrue(sanitize.identifier("x" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8S9").startswith("hash:"))
        for ok in ("claude-opus-5-5", "11111111-1111-4111-8111-111111111111", "mcp__github__task-runner", "a1b2c3"):
            self.assertEqual(sanitize.identifier(ok), ok)

    def _bash_trace(self, commands, name="Bash", key="command"):
        rows = []
        for i, cmd in enumerate(commands):
            rows.append({"type": "assistant", "uuid": "a%d" % i, "sessionId": "s-rh1", "timestamp": "2026-12-08T10:00:%02dZ" % (2 * i),
                         "requestId": "r%d" % i, "message": {"id": "m%d" % i, "model": "claude-opus-5-5", "role": "assistant",
                                                              "content": [{"type": "tool_use", "id": "t%d" % i, "name": name,
                                                                           "input": {key: cmd, "file_path": "/w/c.json"}}],
                                                              "usage": {"input_tokens": 1, "output_tokens": 1}}})
            rows.append({"type": "user", "uuid": "u%d" % i, "sessionId": "s-rh1", "timestamp": "2026-12-08T10:00:%02dZ" % (2 * i + 1),
                         "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t%d" % i,
                                                                  "content": "y" * 80000}]}})
        path = os.path.join(self.tmp, "rh1-%s.jsonl" % name)
        h.write_jsonl(path, rows)
        return path

    def test_end_to_end_content_mode(self):
        cmds = ["curl -u admin:" + PW + " https://api.example.invalid/dump",
                "curl -X POST -d '{\"pass" + "word\": \"s3cretpass77\"}' https://api.example.invalid/login"]
        paths = [self._bash_trace(cmds), self._bash_trace(['{"api_' + 'key": "abcdef1234567890"}'], name="Write", key="content")]
        for path in paths:
            for fmt in (["--format", "json"], ["--detail", "full"]):
                code, out, err = h.run_cli(["analyze", path, "--content-analysis"] + fmt)
                self.assertEqual(code, 0, err)
                for v in (PW, "s3cretpass77", "abcdef1234567890"):
                    self.assertNotIn(v, out)

    def test_glued_openai_key_in_subagent_id_default_mode(self):
        rows = [
            {"type": "assistant", "uuid": "a1", "sessionId": "s-rh1b", "timestamp": "2026-12-08T10:00:00Z",
             "requestId": "r1", "message": {"id": "m1", "model": "claude-opus-5-5", "role": "assistant",
                                            "content": [{"type": "tool_use", "id": "t1", "name": "Agent",
                                                         "input": {"prompt": "do it", "subagent_type": "x"}}],
                                            "usage": {"input_tokens": 1, "output_tokens": 1}}},
            {"type": "user", "uuid": "u1", "sessionId": "s-rh1b", "timestamp": "2026-12-08T10:00:05Z",
             "toolUseResult": {"agentId": OPENAI_GLUED},
             "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}},
        ]
        path = os.path.join(self.tmp, "rh1b.jsonl")
        h.write_jsonl(path, rows)
        code, out, err = h.run_cli(["analyze", path, "--format", "json"])
        self.assertEqual(code, 0, err)
        self.assertNotIn("Ab3dEf6hIj9kLm2nOp5qRs8tUv1wXy4z", out)


# ---------------------------------------------------------------- R2-M1 (final check)

S2 = "Zq7" + "secret" + "Value" + "91x"


class R2M1Redaction(Tmp):
    def test_split_flag_name_value_and_netrc(self):
        red = json.dumps(sanitize.redact_structure({
            "argv": ["deploy", "--pass" + "word", S2],
            "mysql": ["mysql", "-u", "root", "-p", S2 + "m"],
            "curl": ["curl", "-u", "admin:" + S2 + "c", "https://x.invalid"],
            "env": [{"name": "DB_PASS" + "WORD", "value": S2 + "e"}, {"name": "HOME", "value": "/home/u"}],
            "keep": ["run", "--max-tokens", "4096"],
        }))
        for v in (S2, S2 + "m", S2 + "c", S2 + "e"):
            self.assertNotIn(v, red)
        self.assertIn("/home/u", red)
        self.assertIn("4096", red)
        for text in ("- name: DB_PASS" + "WORD\n  value: " + S2,
                     '{"name": "API_' + 'KEY", "value": "' + S2 + '"}',
                     "machine host.example.invalid login bob pass" + "word " + S2):
            self.assertNotIn(S2, sanitize.redact(text)[0], text)

    def test_end_to_end_content_mode(self):
        inputs = [{"argv": ["deploy", "--pass" + "word", S2]},
                  {"env": [{"name": "DB_PASS" + "WORD", "value": S2}]},
                  {"command": "printf 'machine h login bob pass" + "word " + S2 + "' > ~/.netrc"}]
        rows = []
        for i, inp in enumerate(inputs):
            rows.append({"type": "assistant", "uuid": "a%d" % i, "sessionId": "s-r2", "timestamp": "2026-12-08T10:00:%02dZ" % (2 * i),
                         "requestId": "r%d" % i, "message": {"id": "m%d" % i, "model": "claude-opus-5-5", "role": "assistant",
                                                              "content": [{"type": "tool_use", "id": "t%d" % i, "name": "Bash", "input": inp}],
                                                              "usage": {"input_tokens": 1, "output_tokens": 1}}})
            rows.append({"type": "user", "uuid": "u%d" % i, "sessionId": "s-r2", "timestamp": "2026-12-08T10:00:%02dZ" % (2 * i + 1),
                         "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t%d" % i,
                                                                  "content": "z" * 80000}]}})
        path = os.path.join(self.tmp, "r2.jsonl")
        h.write_jsonl(path, rows)
        for fmt in (["--format", "json"], ["--detail", "full"]):
            code, out, err = h.run_cli(["analyze", path, "--content-analysis"] + fmt)
            self.assertEqual(code, 0, err)
            self.assertNotIn(S2, out)
