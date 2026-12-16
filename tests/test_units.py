"""Unit tests for small deterministic helpers."""

import unittest

from tests import helpers as h  # noqa: F401  (sets sys.path)
from token_lens_lib import fingerprint, schema, util
from token_lens_lib.adapters.base import parse_shell_read, patch_targets
from token_lens_lib.adapters.codex import _error_from_output
from token_lens_lib.model import Usage


class Util(unittest.TestCase):
    def test_parse_iso(self):
        self.assertEqual(util.parse_iso("2026-12-01T10:00:00Z"), util.parse_iso("2026-12-01T11:00:00+01:00"))
        self.assertEqual(util.parse_iso("2026-12-01T10:00:00.5Z") - util.parse_iso("2026-12-01T10:00:00Z"), 0.5)
        for bad in (None, "", "yesterday", "2026-13-01T00:00:00Z", 12345):
            self.assertIsNone(util.parse_iso(bad))

    def test_counts_reject_bad_values(self):
        for bad in (True, -1, "12", None, float("nan")):
            self.assertIsNone(util.as_count(bad))
        self.assertEqual(util.as_count(7), 7)

    def test_epoch_bounds(self):
        self.assertIsNone(util.parse_epoch(5))
        self.assertIsNotNone(util.parse_epoch(1796112000000))


class Overlap(unittest.TestCase):
    def test_reasoning_relations(self):
        a = Usage(10, 20, 30, None, None, 40, 15, "subset_of_output")
        self.assertEqual(a.prompt_total(), 60)
        self.assertEqual(a.billable_output(), 40)
        b = Usage(10, 20, 30, None, None, 40, 15, "separate")
        self.assertEqual(b.billable_output(), 55)
        c = Usage(10, None, None, None, None, 5, None)
        self.assertEqual(c.prompt_total(), 10)


class Fingerprints(unittest.TestCase):
    def test_salted_and_normalized(self):
        d1 = fingerprint.internal("path", fingerprint.normalize_path("C:\\work\\a.py"))
        d2 = fingerprint.internal("path", fingerprint.normalize_path("C:/work//a.py"))
        self.assertEqual(d1, d2)
        f1, f2 = fingerprint.Fingerprinter("x"), fingerprint.Fingerprinter("y")
        self.assertNotEqual(f1.public(d1), f2.public(d1))
        self.assertEqual(f1.public(d1), fingerprint.Fingerprinter("x").public(d1))
        self.assertEqual(len(f1.public(d1)), 16)


class ShellParsing(unittest.TestCase):
    def test_reads(self):
        self.assertEqual(parse_shell_read(["bash", "-lc", "cat src/a.py"])[0], "src/a.py")
        self.assertEqual(parse_shell_read("sed -n '1,40p' a.py")[1], "lines:1-40")
        self.assertIsNone(parse_shell_read("cat a.py | head"))
        self.assertIsNone(parse_shell_read("cat a.py; rm b"))
        self.assertEqual(patch_targets("*** Update File: a.py\n*** Add File: b/c.py\n"), ["a.py", "b/c.py"])

    def test_codex_error_detection(self):
        self.assertTrue(_error_from_output('{"output":"x","metadata":{"exit_code":2}}'))
        self.assertFalse(_error_from_output('{"output":"x","metadata":{"exit_code":0}}'))
        self.assertTrue(_error_from_output("Exit code: 1\nWall time: 0.1s"))
        self.assertIsNone(_error_from_output("plain text"))
        self.assertTrue(_error_from_output({"content": "x", "success": False}))


class SchemaValidator(unittest.TestCase):
    def test_rejects_bad_report(self):
        errs = schema.validate_report({"schema": "token-lens.report"})
        self.assertTrue(any("missing required" in e for e in errs))
        good = h.run_json(["capabilities"])[1]
        good["findings"] = [{"id": "F-bad"}]
        self.assertTrue(schema.validate_report(good))


if __name__ == "__main__":
    unittest.main()
