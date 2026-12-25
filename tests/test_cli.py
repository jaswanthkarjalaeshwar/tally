"""CLI contract: commands, formats, exit codes, determinism, pricing, standalone install, large traces."""

import json
import os
import shutil
import tempfile
import time
import unittest

from tests import helpers as h
from tally_lib import __version__, pricing


class Commands(unittest.TestCase):
    def test_version_and_help(self):
        p = h.run_subprocess(["--version"])
        self.assertEqual(p.returncode, 0)
        self.assertIn(__version__, p.stdout)
        p = h.run_subprocess([])
        self.assertEqual(p.returncode, 2)

    def test_capabilities(self):
        code, rep, _ = h.run_json(["capabilities"])
        self.assertEqual(code, 0)
        self.assertEqual(h.schema_errors(rep), [])
        self.assertIn("sqlite3", rep["capabilities"]["available"])
        self.assertEqual(rep["execution"]["mode"], "standard")

    def test_detect(self):
        for path, provider in ((h.CC_MAIN, "claude-code"), (h.CX_RECORDS, "codex"), (h.CX_CUMULATIVE, "codex")):
            code, rep, _ = h.run_json(["detect", path])
            self.assertEqual(code, 0)
            self.assertEqual(rep["detection"]["provider"], provider)
            self.assertEqual(h.schema_errors(rep), [])
        code, rep, _ = h.run_json(["detect", h.NOT_A_TRACE])
        self.assertIsNone(rep["detection"]["provider"])

    def test_unrecognized_input_fails_with_report(self):
        code, rep, err = h.run_json(["analyze", h.NOT_A_TRACE])
        self.assertEqual(code, 4)
        self.assertEqual(rep["status"]["state"], "failed")
        self.assertEqual(h.schema_errors(rep), [])
        self.assertNotIn("Traceback", err)

    def test_markdown_default_and_files(self):
        tmp = tempfile.mkdtemp(prefix="tl-out-")
        try:
            js, md = os.path.join(tmp, "r.json"), os.path.join(tmp, "r.md")
            code, out, err = h.run_cli(["analyze", h.CC_MAIN, "--json-out", js, "--md-out", md])
            self.assertEqual(code, 0)
            self.assertTrue(out.startswith("# tally analysis"))
            with open(js, encoding="utf-8") as fh:
                self.assertEqual(h.schema_errors(json.load(fh)), [])
            with open(md, encoding="utf-8") as fh:
                self.assertIn("## Findings", fh.read())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_the_example_in_the_readme(self):
        """It is what the tool really prints for that session."""
        code, out, _ = h.run_cli(["analyze", h.CC_MAIN, "--deterministic"])
        self.assertEqual(code, 0)
        self.assertGreater(len(h.readme_example()), 5)
        self.assertEqual(h.not_printed(h.readme_example(), out), [])

    def test_deterministic_output_is_reproducible(self):
        a = h.run_cli(["analyze", h.CC_MAIN, "--format", "json", "--deterministic"])[1]
        b = h.run_cli(["analyze", h.CC_MAIN, "--format", "json", "--deterministic"])[1]
        self.assertEqual(a, b)
        rep = json.loads(a)
        self.assertIsNone(rep["resources"]["elapsed_ms"])
        self.assertEqual(rep["run"]["started_at"], "1970-01-01T00:00:00.000Z")
        self.assertEqual(rep["scope"]["fingerprint_salt"], "derived")

    def test_fingerprint_salt(self):
        def fp(extra):
            rep = h.run_json(["analyze", h.CC_MAIN] + extra, deterministic=False)[1]
            return [f["details"]["target_fp"] for f in rep["findings"] if f["category"] == "duplicate_read"][0]
        self.assertEqual(fp(["--fingerprint-salt", "s1"]), fp(["--fingerprint-salt", "s1"]))
        self.assertNotEqual(fp(["--fingerprint-salt", "s1"]), fp(["--fingerprint-salt", "s2"]))
        self.assertNotEqual(fp([]), fp([]))

    def test_fail_on_gate(self):
        code, rep, _ = h.run_json(["analyze", h.CC_MAIN, "--fail-on", "low"])
        self.assertEqual(code, 1)
        self.assertTrue(rep["gate"]["failed"])
        code, rep, _ = h.run_json(["analyze", h.CC_MAIN, "--fail-on", "high"])
        self.assertEqual(code, 0)

    def test_bad_numbers_are_usage_errors(self):
        code, out, err = h.run_cli(["analyze", h.CC_MAIN, "--max-events", "0"])
        self.assertEqual(code, 2)
        code, out, err = h.run_cli(["analyze", h.CC_MAIN, "--idle-gap", "-1"])
        self.assertEqual(code, 2)


class Pricing(unittest.TestCase):
    def test_bundled_tables_valid(self):
        tables = pricing.load_tables()
        self.assertEqual({t["provider"] for t in tables}, {"anthropic", "openai"})
        for t in tables:
            self.assertEqual(pricing.validate_table(t), [])
        code, rep, _ = h.run_json(["pricing", "show"])
        self.assertEqual(code, 0)
        self.assertEqual(h.schema_errors(rep), [])

    def test_validate_command(self):
        code, rep, _ = h.run_json(["pricing", "validate", h.STALE_PRICING])
        self.assertEqual(code, 0)
        self.assertTrue(rep["pricing"]["valid"])
        tmp = tempfile.mkdtemp(prefix="tl-price-")
        try:
            bad = os.path.join(tmp, "bad.json")
            with open(bad, "w", encoding="utf-8") as fh:
                json.dump({"schema": "tally.pricing", "provider": "x", "currency": "EUR",
                           "unit": "per_million_tokens", "retrieved_at": "2026-13-01", "sources": [],
                           "models": [{"model": "m", "prices": {"input": -1, "output": 1, "bogus": 2}}]}, fh)
            code, rep, _ = h.run_json(["pricing", "validate", bad])
            self.assertEqual(code, 1)
            self.assertGreaterEqual(len(rep["pricing"]["errors"]), 4)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_stale_table_warns_and_unknown_model_stays_unknown(self):
        code, rep, _ = h.run_json(["analyze", h.CC_MAIN, "--pricing", h.STALE_PRICING])
        codes = {w["code"] for w in rep["warnings"]}
        self.assertIn("pricing_stale", codes)
        self.assertAlmostEqual(rep["cost"]["estimate"]["total_usd"], 0.0651645, places=9)
        code, rep, _ = h.run_json(["analyze", h.CX_RECORDS, "--pricing", h.STALE_PRICING])
        self.assertIsNone(rep["cost"]["estimate"]["total_usd"])
        self.assertEqual(rep["cost"]["estimate"]["unpriced_models"], {"gpt-5.6-luna": 3})
        self.assertIn("unknown_price", {w["code"] for w in rep["warnings"]})

    def test_modifiers_fast_geo_long_context(self):
        from tally_lib.model import Usage
        book = pricing.PriceBook(pricing.load_tables())
        entry, table = book.lookup("claude-opus-5-5")
        u = Usage(1000, 0, 0, 0, 0, 1000, None, "subset_of_output", speed="fast", inference_geo="us")
        usd, comps, flags = pricing.price_record(entry, table, u)
        self.assertAlmostEqual(usd, (1000 * 8 + 1000 * 40) * 1.1 / 1e6, places=12)
        self.assertIn("fast_mode", flags)
        entry, table = book.lookup("claude-haiku-5-5")
        u = Usage(100001, 0, 0, None, None, 10, None, "subset_of_output")
        usd, comps, flags = pricing.price_record(entry, table, u)
        self.assertIn("long_context", flags)
        self.assertAlmostEqual(usd, (100001 * 0.50 + 10 * 2.50) / 1e6, places=12)
        self.assertIsNone(book.lookup("claude-opus-5-7"))
        self.assertEqual(book.lookup("anthropic.claude-sonnet-4-5-20250929-v1:0")[0]["model"], "claude-sonnet-4-5")


class Standalone(unittest.TestCase):
    def test_copied_skill_runs_isolated_from_odd_path(self):
        tmp = tempfile.mkdtemp(prefix="tl standalone ü ")
        try:
            dest = os.path.join(tmp, "skills dir é", "tally")
            shutil.copytree(h.SKILL, dest, ignore=shutil.ignore_patterns("__pycache__"))
            script = os.path.join(dest, "scripts", "tally.py")
            p = h.run_subprocess(["analyze", h.CC_MAIN, "--format", "json", "--deterministic"], script=script, cwd=tmp)
            self.assertEqual(p.returncode, 0, p.stderr)
            rep = json.loads(p.stdout)
            self.assertEqual(rep["usage"]["totals"]["processed_total"], 44455)
            self.assertEqual(rep["cost"]["estimate"]["tables"][0]["ref"], "anthropic.json")
            p = h.run_subprocess(["capabilities", "--format", "json"], script=script, cwd=tmp)
            self.assertEqual(p.returncode, 0, p.stderr)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class LargeTrace(unittest.TestCase):
    def test_200k_lines_stream_within_bound(self):
        tmp = tempfile.mkdtemp(prefix="tl-large-")
        try:
            path = os.path.join(tmp, "66666666-6666-4666-8666-666666666666.jsonl")
            expect = h.make_large_claude(path, 100000)
            t0 = time.monotonic()
            code, rep, err = h.run_json(["analyze", path, "--no-pricing"])
            elapsed = time.monotonic() - t0
            self.assertEqual(code, 0, err)
            self.assertEqual(rep["coverage"]["lines_total"], 200000)
            t = rep["usage"]["totals"]
            for k, v in expect.items():
                self.assertEqual(t[k], v, k)
            self.assertLess(elapsed, 180.0, "streaming analysis took %.1f s" % elapsed)
            code, rep, err = h.run_json(["analyze", path, "--no-pricing", "--max-events", "1000"])
            self.assertEqual(code, 0)
            self.assertEqual(rep["status"]["state"], "partial")
            self.assertTrue(any("max_events" in r for r in rep["status"]["reasons"]))
            self.assertIsNone(rep["inputs"][0]["sha256"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
