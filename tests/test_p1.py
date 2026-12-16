"""P1 features: generic adapter, OTel preset, compare, simulate, forecast, discover."""

import json
import os
import shutil
import tempfile
import unittest

from tests import helpers as h
from token_lens_lib.extra_commands import encode_claude_project


def totals(rep):
    t = rep["usage"]["totals"]
    return {k: t[k] for k in ("records", "input_uncached", "cache_read", "cache_write", "output_total", "processed_total")}


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="tl-p1-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, name, obj):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh)
        return path


class Generic(Tmp):
    def test_mapping_incremental_subset_dedupe(self):
        code, rep, err = h.run_json(["analyze", h.GENERIC, "--provider", "generic", "--mapping", h.GENERIC_MAP])
        self.assertEqual(code, 0, err)
        self.assertEqual(h.schema_errors(rep), [])
        self.assertEqual(totals(rep), {"records": 3, "input_uncached": 4200, "cache_read": 1400, "cache_write": None,
                                       "output_total": 480, "processed_total": 6080})
        self.assertAlmostEqual(rep["cost"]["estimate"]["total_usd"], 0.00965, places=12)
        self.assertEqual(rep["accounting"]["sessions"][0]["duplicate_usage_records"], 1)
        self.assertEqual(rep["durations"]["per_session"][0]["critical_path"]["chain"], ["planner", "worker"])
        self.assertEqual(rep["tools"]["calls"], 1)

    def test_mapping_cumulative_with_reset(self):
        rows = [{"t": "2026-12-05T10:00:0%dZ" % i, "in": a, "out": b} for i, (a, b) in
                enumerate([(100, 10), (100, 10), (250, 30), (40, 5), (90, 12)])]
        path = os.path.join(self.tmp, "c.jsonl")
        h.write_jsonl(path, rows)
        m = self.write("m.json", {"schema": "token-lens.mapping", "format": "jsonl",
                                  "fields": {"timestamp": "/t", "input_tokens": "/in", "output_tokens": "/out"},
                                  "semantics": {"usage_mode": "cumulative", "cached_input": "separate",
                                                "dedupe": "none"}})
        code, rep, err = h.run_json(["analyze", path, "--provider", "generic", "--mapping", m])
        self.assertEqual(code, 0, err)
        # segment finals: (250, 30) + (90, 12)
        self.assertEqual(rep["usage"]["totals"]["input_uncached"], 340)
        self.assertEqual(rep["usage"]["totals"]["output_total"], 42)

    def test_invalid_mapping_is_usage_error(self):
        m = self.write("bad.json", {"schema": "token-lens.mapping", "format": "csv", "fields": {"nope": "x"},
                                    "semantics": {"usage_mode": "sometimes"}})
        code, out, err = h.run_cli(["analyze", h.GENERIC, "--provider", "generic", "--mapping", m])
        self.assertEqual(code, 2)
        self.assertIn("invalid mapping", err)

    def test_otel_preset(self):
        def attr(k, v):
            key = "intValue" if isinstance(v, int) else "stringValue"
            return {"key": k, "value": {key: str(v) if key == "intValue" else v}}
        doc = {"resourceSpans": [{"scopeSpans": [{"spans": [
            {"spanId": "s1", "startTimeUnixNano": "1796112000000000000", "attributes": [
                attr("gen_ai.response.model", "gpt-5.4"), attr("gen_ai.usage.input_tokens", 1000),
                attr("gen_ai.usage.cache_read.input_tokens", 200), attr("gen_ai.usage.output_tokens", 50)]},
            {"spanId": "s2", "startTimeUnixNano": "1796112005000000000", "attributes": [
                attr("gen_ai.response.model", "gpt-5.4"), attr("gen_ai.usage.input_tokens", 1500),
                attr("gen_ai.usage.output_tokens", 70)]}]}]}]}
        path = self.write("trace.json", doc)
        code, rep, err = h.run_json(["analyze", path])
        self.assertEqual(code, 0, err)
        self.assertEqual(rep["usage"]["totals"]["input_uncached"], 800 + 1500)
        self.assertEqual(rep["usage"]["totals"]["cache_read"], 200)
        self.assertIn("otel_preset_experimental", {w["code"] for w in rep["warnings"]})


class Compare(Tmp):
    def test_no_verdict_without_comparability(self):
        code, rep, err = h.run_json(["compare", h.CX_RECORDS, h.CX_CUMULATIVE])
        self.assertEqual(code, 0, err)
        self.assertEqual(h.schema_errors(rep), [])
        self.assertIsNone(rep["comparison"]["verdict"])
        d = rep["comparison"]["deltas_vs_first"][0]["metrics"]["tokens_processed"]
        self.assertEqual(d["delta"], 5230 - 5730)

    def test_verdict_is_user_claim_and_reports_accepted(self):
        out = os.path.join(self.tmp, "a.json")
        code, _, _ = h.run_cli(["analyze", h.CX_RECORDS, "--json-out", out, "--deterministic"])
        self.assertEqual(code, 0)
        db = h.build_opencode_db(os.path.join(self.tmp, "oc.db"))
        code, rep, err = h.run_json(["compare", out, db + "#ses_root", "--assume-comparable"])
        self.assertEqual(code, 0, err)
        self.assertEqual(rep["comparison"]["verdict"]["basis"], "user_claim")
        self.assertEqual(rep["comparison"]["sessions"][0]["source"], "report (untrusted, validated)")
        self.assertIn("Quality was not assessed", rep["comparison"]["verdict"]["note"])

    def test_tampered_report_rejected(self):
        bad = self.write("bad.json", {"schema": "token-lens.report", "usage": {}})
        code, out, err = h.run_cli(["compare", bad, h.CX_RECORDS])
        self.assertEqual(code, 2)


class Simulate(unittest.TestCase):
    def test_ranges_and_labels(self):
        code, rep, err = h.run_json(["simulate", h.CC_MAIN])
        self.assertEqual(code, 0, err)
        self.assertEqual(h.schema_errors(rep), [])
        sc = {s["scenario"]: s for s in rep["simulation"]["scenarios"]}
        dup = sc["remove_duplicate_reads"]
        self.assertEqual(dup["tokens"], {"low": 142, "high": 1520})
        self.assertEqual(dup["label"], "counterfactual estimate, not a guaranteed saving")
        exp = sc["avoid_cache_expiry"]
        self.assertEqual(exp["tokens"], {"low": 2250, "high": 4500})
        self.assertAlmostEqual(exp["usd"]["high"], 4500 * (5 - 0.2) / 1e6, places=12)
        self.assertEqual(sc["trim_oversized_results"]["tokens"], {"low": 0, "high": 0})

    def test_bad_assumption(self):
        code, out, err = h.run_cli(["simulate", h.CC_MAIN, "--assume", "avoidable_share=3"])
        self.assertEqual(code, 2)


class Forecast(unittest.TestCase):
    def test_projection_and_small_sample(self):
        code, rep, err = h.run_json(["forecast", h.CX_RECORDS, h.CX_CUMULATIVE, h.CC_MAIN, "--sessions", "20"])
        self.assertEqual(code, 0, err)
        self.assertEqual(h.schema_errors(rep), [])
        pt = rep["forecast"]["metrics"]["tokens_processed"]["projected_total"]
        self.assertEqual(pt["low"], 5230 * 20)
        self.assertEqual(pt["high"], 44455 * 20)
        self.assertAlmostEqual(pt["expected"], (5730 + 5230 + 44455) / 3 * 20, delta=0.01)
        self.assertIn("small_sample", {w["code"] for w in rep["warnings"]})
        self.assertIn("no rate-limit, reset or subscription-quota modelling", rep["forecast"]["assumptions"])

    def test_single_session_is_partial(self):
        code, rep, err = h.run_json(["forecast", h.CX_RECORDS])
        self.assertEqual(rep["status"]["state"], "partial")


class Discover(Tmp):
    def test_claude_code_metadata_only(self):
        project = os.path.join(self.tmp, "my project.v2")
        os.makedirs(project)
        store = os.path.join(self.tmp, "store")
        folder = os.path.join(store, encode_claude_project(project)[0])
        os.makedirs(os.path.join(folder, h.CC_SID, "subagents"))
        shutil.copy(h.CC_MAIN, os.path.join(folder, h.CC_SID + ".jsonl"))
        open(os.path.join(folder, h.CC_SID, "subagents", "agent-x.jsonl"), "w").close()
        code, rep, err = h.run_json(["discover", "--provider", "claude-code", "--project-dir", project,
                                     "--store-root", store])
        self.assertEqual(code, 0, err)
        self.assertEqual(h.schema_errors(rep), [])
        c = rep["discovery"]["candidates"]
        self.assertEqual(len(c), 1)
        self.assertEqual(c[0]["subagent_files"], 1)
        self.assertFalse(rep["discovery"]["content_read"])

    def test_codex_match_cwd(self):
        store = os.path.join(self.tmp, "sessions")
        day = os.path.join(store, "2026", "12", "02")
        os.makedirs(day)
        project = os.path.join(self.tmp, "proj")
        os.makedirs(project)
        with open(h.CX_RECORDS, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        first = json.loads(lines[0])
        first["payload"]["cwd"] = os.path.abspath(project)
        lines[0] = json.dumps(first)
        with open(os.path.join(day, os.path.basename(h.CX_RECORDS)), "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        shutil.copy(h.CX_CUMULATIVE, day)
        code, rep, err = h.run_json(["discover", "--provider", "codex", "--store-root", store])
        self.assertEqual(code, 0, err)
        self.assertEqual(len(rep["discovery"]["candidates"]), 2)
        self.assertFalse(rep["discovery"]["content_read"])
        code, rep, err = h.run_json(["discover", "--provider", "codex", "--store-root", store, "--match-cwd",
                                     "--project-dir", project])
        self.assertTrue(rep["discovery"]["content_read"])
        self.assertEqual([c["ref"] for c in rep["discovery"]["candidates"]], [os.path.basename(h.CX_RECORDS)])

    def test_opencode_sessions(self):
        project = os.path.join(self.tmp, "oc project")
        os.makedirs(project)
        db = h.build_opencode_db(os.path.join(self.tmp, "opencode.db"), directory=os.path.abspath(project))
        code, rep, err = h.run_json(["discover", "--provider", "opencode", "--store-root", db, "--project-dir", project])
        self.assertEqual(code, 0, err)
        ids = sorted(c["session"] for c in rep["discovery"]["candidates"])
        self.assertEqual(ids, ["ses_child", "ses_root"])
        self.assertNotIn(h.CANARY, json.dumps(rep))

    def test_broad_root_refused(self):
        code, rep, err = h.run_json(["discover", "--provider", "codex", "--store-root", os.path.expanduser("~")])
        self.assertEqual(code, 3)


if __name__ == "__main__":
    unittest.main()
