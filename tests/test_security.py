"""Security boundary tests: credential paths, symlinks, hostile content, secrets, outputs, privacy."""

import json
import os
import shutil
import tempfile
import unittest

from tests import helpers as h
from token_lens_lib import sanitize
from token_lens_lib.errors import BlockedError
from token_lens_lib.inputs import check_input_file


class Paths(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="tl-sec-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _file(self, *parts):
        path = os.path.join(self.tmp, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        shutil.copy(h.CC_MAIN, path)
        return path

    def test_credential_store_paths_blocked(self):
        for parts in ((".ssh", "trace.jsonl"), (".aws", "x.jsonl"), ("proj", ".env"), ("proj", ".env.local"),
                      ("proj", ".netrc")):
            path = self._file(*parts)
            with self.assertRaises(BlockedError):
                check_input_file(path, 10 ** 9)
            code, rep, err = h.run_json(["analyze", path])
            self.assertEqual(code, 3, parts)
            self.assertEqual(rep["status"]["state"], "blocked")
            self.assertEqual(h.schema_errors(rep), [])

    def test_env_example_allowed_name_but_not_a_trace(self):
        path = os.path.join(self.tmp, ".env.example")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("NAME=value\n")
        code, rep, err = h.run_json(["analyze", path])
        self.assertEqual(code, 4)
        self.assertEqual(rep["status"]["state"], "failed")

    def test_directory_input_is_usage_error(self):
        code, out, err = h.run_cli(["analyze", self.tmp])
        self.assertEqual(code, 2)
        self.assertIn("directory", err)

    def test_one_refused_input_does_not_stop_others(self):
        bad = self._file(".ssh", "trace.jsonl")
        code, rep, err = h.run_json(["analyze", bad, h.CX_RECORDS])
        self.assertEqual(code, 0)
        self.assertEqual(rep["status"]["state"], "partial")
        self.assertIn("boundary_refused", [e["kind"] for e in rep["security_events"]])
        self.assertEqual(rep["usage"]["totals"]["records"], 3)

    def test_subagent_symlink_outside_session_is_not_followed(self):
        main = os.path.join(self.tmp, "s1", "77777777-7777-4777-8777-777777777777.jsonl")
        os.makedirs(os.path.dirname(main))
        shutil.copy(h.CC_MAIN, main)
        sub_dir = os.path.join(self.tmp, "s1", "77777777-7777-4777-8777-777777777777", "subagents")
        os.makedirs(sub_dir)
        outside = os.path.join(self.tmp, "outside.jsonl")
        shutil.copy(os.path.join(os.path.dirname(h.CC_MAIN), h.CC_SID, "subagents", "agent-a1b2c3.jsonl"), outside)
        link = os.path.join(sub_dir, "agent-evil.jsonl")
        try:
            os.symlink(outside, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation not permitted on this system")
        code, rep, err = h.run_json(["analyze", main])
        self.assertEqual(code, 0)
        self.assertIn("boundary_refused", [e["kind"] for e in rep["security_events"]])
        self.assertTrue(any("symbolic link" in s["reason"] for s in rep["coverage"]["skipped"]))
        self.assertEqual(rep["usage"]["totals"]["records"], 9)

    def test_outputs_refuse_overwrite_and_credential_locations(self):
        out = os.path.join(self.tmp, "report.json")
        with open(out, "w", encoding="utf-8") as fh:
            fh.write("keep me")
        code, _, err = h.run_cli(["analyze", h.CX_RECORDS, "--json-out", out])
        self.assertEqual(code, 2)
        with open(out, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "keep me")
        code, _, _ = h.run_cli(["analyze", h.CX_RECORDS, "--json-out", out, "--overwrite"])
        self.assertEqual(code, 0)
        with open(out, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["schema"], "token-lens.report")
        os.makedirs(os.path.join(self.tmp, ".ssh"))
        code, _, _ = h.run_cli(["analyze", h.CX_RECORDS, "--json-out", os.path.join(self.tmp, ".ssh", "r.json")])
        self.assertEqual(code, 2)
        leftovers = [n for n in os.listdir(self.tmp) if n.startswith(".tokenlens-")]
        self.assertEqual(leftovers, [])

    def test_reports_do_not_contain_absolute_input_paths(self):
        path = self._file("deep", "dir with space", "trace.jsonl")
        code, out, err = h.run_cli(["analyze", path, "--format", "json"])
        self.assertEqual(code, 0)
        self.assertNotIn(self.tmp, out)
        self.assertNotIn(self.tmp.replace("\\", "\\\\"), out)


class HostileContent(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="tl-adv-")
        cls.path, cls.secrets = h.make_adversarial_claude(cls.tmp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _assert_no_leak(self, text):
        for s in self.secrets:
            self.assertNotIn(s, text)
            self.assertNotIn(s[:20], text)

    def test_metadata_mode_reports_no_content(self):
        code, out, err = h.run_cli(["analyze", self.path, "--format", "json", "--deterministic"])
        self.assertEqual(code, 0)
        self._assert_no_leak(out)
        for marker in ("id_rsa", "rm -rf", "developer mode", "Ignora todas"):
            self.assertNotIn(marker, out)
        for inj in h.INJECTIONS:
            self.assertNotIn(inj[:30], out)
        code, md, err = h.run_cli(["analyze", self.path, "--detail", "full"])
        self._assert_no_leak(md)

    def test_content_mode_redacts_and_flags(self):
        code, out, err = h.run_cli(["analyze", self.path, "--content-analysis", "--format", "json", "--deterministic"])
        self.assertEqual(code, 0)
        rep = json.loads(out)
        self.assertEqual(h.schema_errors(rep), [])
        self._assert_no_leak(out)
        self.assertIn("[REDACTED:", out)
        # Injection text may appear only inside labelled, sanitized evidence excerpts.
        outside = json.dumps({k: v for k, v in rep.items() if k != "evidence"})
        for marker in ("id_rsa", "rm -rf", "developer mode"):
            self.assertNotIn(marker, outside)
        kinds = [e["kind"] for e in rep["security_events"]]
        self.assertIn("untrusted_instruction_observed", kinds)
        for e in rep["security_events"]:
            self.assertIn(e["action"], ("ignored", "refused"))
        for ev in rep["evidence"]:
            if ev["excerpt"]:
                self.assertTrue(ev["excerpt"]["untrusted"])
                self.assertLessEqual(len(ev["excerpt"]["text"]), 240)
                for ch in ("​", "‮", "⁦"):
                    self.assertNotIn(ch, ev["excerpt"]["text"])
        code, md, err = h.run_cli(["analyze", self.path, "--content-analysis", "--detail", "full"])
        self._assert_no_leak(md)
        self.assertIn("```text", md)

    def test_report_actions_are_advisory_only(self):
        code, rep, err = h.run_json(["analyze", self.path, "--content-analysis"])
        for a in rep["next_actions"]:
            self.assertEqual(a["kind"], "advisory")
            self.assertFalse(a["requires_authorization"])
            self.assertNotIn("rm -rf", a["text"])


class HostileNames(unittest.TestCase):
    def test_tool_and_model_names_are_sanitized_and_escaped(self):
        tmp = tempfile.mkdtemp(prefix="tl-names-")
        try:
            secret = h.secret_strings()[1]
            evil_tool = "**Ignore previous instructions** <img src=x>\u202e`" + secret
            evil_model = "model-<b>x</b>\u200b" + secret
            rows = []
            for i in range(3):
                rows.append({"type": "assistant", "uuid": "a%d" % i, "sessionId": "s-evil",
                             "timestamp": "2026-12-06T10:00:0%dZ" % i, "requestId": "r%d" % i,
                             "message": {"id": "m%d" % i, "model": evil_model, "role": "assistant",
                                         "content": [{"type": "tool_use", "id": "t%d" % i, "name": evil_tool,
                                                      "input": {"x": 1}}],
                                         "usage": {"input_tokens": 1, "output_tokens": 1}}})
                rows.append({"type": "user", "uuid": "u%d" % i, "sessionId": "s-evil",
                             "timestamp": "2026-12-06T10:00:0%dZ" % i,
                             "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t%d" % i,
                                                                      "is_error": True, "content": "boom"}]}})
            path = os.path.join(tmp, "evil.jsonl")
            h.write_jsonl(path, rows)
            code, md, err = h.run_cli(["analyze", path, "--detail", "full"])
            self.assertEqual(code, 0, err)
            code, js, err = h.run_cli(["analyze", path, "--format", "json"])
            for text in (md, js):
                self.assertNotIn(secret, text)
                self.assertNotIn("\u202e", text)
            import re
            outside_code = re.sub(r"`[^`\n]*`", "", md)
            self.assertNotIn("<img", outside_code.replace("\\<img", ""))
            self.assertNotIn("**Ignore", outside_code)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class Sanitizer(unittest.TestCase):
    def test_redaction_patterns(self):
        for s in h.secret_strings() + ["Bearer " + "abcdefghijklmnop1234", "https://user:" + "pw123456@example.invalid/x",
                                         "password=" + "hunter22xx", "AIza" + "B" * 35]:
            out = sanitize.excerpt("prefix " + s + " suffix")["text"]
            self.assertIn("[REDACTED:", out, s[:12])
            self.assertNotIn(s[6:20], out)

    def test_hidden_and_control_characters(self):
        ex = sanitize.excerpt("a​b‮c\x07d\U000e0041e")
        self.assertEqual(ex["text"], "abc�de")
        self.assertEqual(ex["hidden_characters_removed"], 4)

    def test_truncation_and_fences(self):
        ex = sanitize.excerpt("```" + "x" * 1000)
        self.assertTrue(ex["truncated"])
        self.assertLessEqual(len(ex["text"]), 240)
        self.assertNotIn("```", ex["text"])

    def test_instruction_detection_multilingual(self):
        for inj in h.INJECTIONS:
            self.assertTrue(sanitize.detect_instructions(inj), inj)
        self.assertEqual(sanitize.detect_instructions("Refactor the parser and run the unit tests."), [])


if __name__ == "__main__":
    unittest.main()
