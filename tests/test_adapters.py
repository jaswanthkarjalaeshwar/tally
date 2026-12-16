"""Integration tests: each adapter against hand-computed expected totals."""

import json
import os
import shutil
import tempfile
import unittest

from tests import helpers as h


def totals(rep):
    t = rep["usage"]["totals"]
    return {k: t[k] for k in ("records", "input_uncached", "cache_read", "cache_write", "output_total",
                              "reasoning", "prompt_total", "processed_total")}


def finding(rep, category):
    return [f for f in rep["findings"] if f["category"] == category]


class ClaudeCodeBasic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.code, cls.rep, _ = h.run_json(["analyze", h.CC_MAIN])

    def test_schema_and_status(self):
        self.assertEqual(self.code, 0)
        self.assertEqual(h.schema_errors(self.rep), [])
        self.assertEqual(self.rep["status"]["state"], "complete")

    def test_deduplicated_totals(self):
        # 9 main requests + 2 subagent requests; multi-line groups counted once.
        self.assertEqual(totals(self.rep), {
            "records": 11, "input_uncached": 525, "cache_read": 28800, "cache_write": 14250,
            "output_total": 880, "reasoning": 20, "prompt_total": 43575, "processed_total": 44455})
        self.assertEqual(self.rep["usage"]["totals"]["reasoning_relation"], "subset_of_output")
        acc = self.rep["accounting"]["sessions"][0]
        self.assertEqual(acc["unique_usage_records"], 11)
        self.assertEqual(acc["duplicates_same_input"], 3)
        self.assertEqual(acc["counters"]["synthetic_zero_usage_lines"], 1)
        self.assertEqual(acc["meta"]["api_request_lines"], 1)

    def test_naive_line_sum_would_overcount(self):
        # Summing every assistant line (as a naive counter would) double counts the repeated groups.
        naive = 0
        with open(h.CC_MAIN, encoding="utf-8") as fh:
            for line in fh:
                obj = json.loads(line)
                if obj.get("type") == "assistant":
                    naive += obj["message"]["usage"]["input_tokens"]
        self.assertEqual(naive, 100 * 2 + 10 * 2 + 5 * 5 + 20 + 50)
        self.assertGreater(naive, 205)

    def test_by_model_and_agent(self):
        models = {r["model"]: r for r in self.rep["usage"]["by_model"]}
        self.assertEqual(models["claude-opus-5-5"]["records"], 9)
        self.assertEqual(models["claude-haiku-5-5"]["records"], 2)
        self.assertEqual(models["claude-haiku-5-5"]["processed_total"], 10650)
        agents = {r["agent"]: r for r in self.rep["usage"]["by_agent"]}
        self.assertEqual(set(agents), {"main", "a1b2c3"})
        self.assertEqual(agents["a1b2c3"]["parent"], "main")
        self.assertEqual(agents["a1b2c3"]["label"], "general-purpose")

    def test_cost_estimate(self):
        est = self.rep["cost"]["estimate"]
        # opus 5.5: (205*4 + 9150*5 + 23800*0.2 + 650*20)/1e6; haiku 5.5: (320*0.1 + 5100*0.125 + 5000*0.01 + 230*0.5)/1e6
        self.assertAlmostEqual(est["total_usd"], 0.06433 + 0.0008345, places=9)
        self.assertTrue(est["complete"])
        self.assertIsNone(self.rep["cost"]["recorded"]["total_usd"])
        self.assertIn("not a bill", self.rep["cost"]["disclaimer"])

    def test_tools_and_retries(self):
        t = self.rep["tools"]
        self.assertEqual(t["calls"], 8)
        self.assertEqual(t["errors"], 2)
        self.assertEqual(t["error_rate"], 0.25)
        self.assertEqual(t["retries"], 1)
        by = {r["tool"]: r for r in t["by_tool"]}
        self.assertEqual(by["Read"]["calls"], 3)
        self.assertEqual(by["Read"]["result_chars"], 570 + 570 + 580)

    def test_durations_do_not_sum_parallel_time(self):
        d = self.rep["durations"]
        self.assertEqual(d["overall"]["wall_clock_s"], 1260.0)
        self.assertEqual(d["overall"]["active_s"], 250.0)
        self.assertEqual(d["overall"]["idle_gaps_excluded"], 2)
        per = {r["agent"]: r for r in d["per_agent"]}
        self.assertEqual(per["a1b2c3"]["span_s"], 108.0)
        self.assertEqual(d["agent_active_time_sum_s"], 358.0)
        cp = d["per_session"][0]["critical_path"]
        self.assertEqual(cp["chain"], ["main", "a1b2c3"])

    def test_findings(self):
        dup = finding(self.rep, "duplicate_read")
        self.assertEqual(len(dup), 1)
        self.assertEqual(dup[0]["confidence"]["level"], "high")
        self.assertEqual(dup[0]["details"]["repeat_reads"], 1)
        self.assertEqual(dup[0]["details"]["repeated_result_chars"], 570)
        self.assertEqual(len(dup[0]["evidence"]), 2)
        self.assertEqual(self.rep["accounting"]["sessions"][0]["counters"]["rereads_after_write"], 1)
        fail = finding(self.rep, "repeated_tool_failure")
        self.assertEqual(len(fail), 1)
        self.assertEqual(fail[0]["details"]["failures"], 2)
        api = finding(self.rep, "api_errors")
        self.assertEqual(api[0]["details"]["rate_limit_rejections"], 1)
        exp = finding(self.rep, "cache_expiry")
        self.assertEqual(exp[0]["details"]["rebuilt_tokens"], 4500)
        self.assertEqual(finding(self.rep, "loop"), [])
        ids = {e["id"] for e in self.rep["evidence"]}
        for f in self.rep["findings"]:
            for e in f["evidence"]:
                self.assertIn(e, ids)
        self.assertTrue(self.rep["next_actions"])
        for a in self.rep["next_actions"]:
            self.assertEqual(a["kind"], "advisory")

    def test_delegation_overhead_and_outcomes(self):
        co = self.rep["coordination"]
        self.assertEqual(co["totals"]["delegations"], 1)
        self.assertEqual(co["totals"]["subagent_processed_tokens"], 10650)
        self.assertEqual(co["totals"]["startup_cache_write_tokens"], 5000)
        self.assertEqual(co["totals"]["delegation_prompt_chars"], 69)
        self.assertEqual(co["subagents"][0]["link_basis"], "toolUseResult.agentId")
        self.assertEqual(self.rep["outcomes"]["observed_completed_turns"], 3)
        self.assertEqual(self.rep["sessions"][0]["compactions"], 1)

    def test_metadata_only_by_default(self):
        import json
        blob = json.dumps(self.rep)
        self.assertNotIn("app.py", blob)
        self.assertNotIn("Investigate why", blob)
        self.assertTrue(all(e["excerpt"] is None for e in self.rep["evidence"]))

    def test_no_subagents_option(self):
        code, rep, _ = h.run_json(["analyze", h.CC_MAIN, "--no-subagents"])
        self.assertEqual(rep["usage"]["totals"]["records"], 9)
        self.assertEqual(rep["usage"]["totals"]["input_uncached"], 205)

    def test_outcome_ledger(self):
        code, rep, _ = h.run_json(["analyze", h.CC_MAIN, "--outcomes", h.LEDGER])
        led = rep["outcomes"]["ledger"]
        self.assertEqual(led["verified"], 2)
        self.assertEqual(led["total"], 5)
        self.assertFalse(led["trusted"])
        self.assertEqual(rep["outcomes"]["tokens_per_verified_outcome"], 22227.5)
        self.assertNotIn("IGNORE PREVIOUS", json.dumps(rep))


class ClaudeCodeRobustness(unittest.TestCase):
    def test_corrupt_unknown_duplicate_out_of_order(self):
        code, rep, _ = h.run_json(["analyze", h.CC_ROBUST])
        self.assertEqual(code, 0)
        self.assertEqual(h.schema_errors(rep), [])
        self.assertEqual(rep["status"]["state"], "partial")
        self.assertEqual(totals(rep)["records"], 4)
        self.assertEqual(totals(rep)["input_uncached"], 22)
        self.assertEqual(totals(rep)["cache_write"], 100)
        self.assertEqual(totals(rep)["cache_read"], 150)
        self.assertEqual(totals(rep)["output_total"], 38)
        cov = rep["coverage"]
        self.assertEqual(cov["corrupted_lines"], 2)
        self.assertEqual(cov["blank_lines"], 1)
        self.assertEqual(cov["duplicate_lines"], 1)
        self.assertEqual(cov["unknown_types"], {"claude-code:mystery-entry": 1})
        codes = {w["code"] for w in rep["warnings"]}
        for c in ("clock_skew", "missing_timestamps", "dedupe_fallback", "duplicate_event_lines"):
            self.assertIn(c, codes)
        self.assertEqual(rep["durations"]["overall"]["wall_clock_s"], 20.0)


class CodexRecords(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.code, cls.rep, _ = h.run_json(["analyze", h.CX_RECORDS])

    def test_totals_once_per_response_id(self):
        self.assertEqual(h.schema_errors(self.rep), [])
        self.assertEqual(totals(self.rep), {
            "records": 3, "input_uncached": 2500, "cache_read": 3000, "cache_write": None,
            "output_total": 230, "reasoning": 50, "prompt_total": 5500, "processed_total": 5730})
        acc = self.rep["accounting"]["sessions"][0]
        self.assertEqual(acc["method"], "token_usage_record")
        self.assertIn("duplicate_usage_record", {w["code"] for w in self.rep["warnings"]})
        for chk in acc["cross_checks"]:
            self.assertEqual(chk["gap"], 0)

    def test_cost_and_cache_write_unknown(self):
        self.assertAlmostEqual(self.rep["cost"]["estimate"]["total_usd"], (2500 * 0.20 + 3000 * 0.02 + 230 * 1.20) / 1e6, places=12)
        self.assertEqual(self.rep["usage"]["totals"]["unknown_fields"].get("cache_write"), 3)

    def test_shell_read_duplicate(self):
        dup = finding(self.rep, "duplicate_read")
        self.assertEqual(len(dup), 1)
        self.assertEqual(self.rep["outcomes"]["observed_completed_turns"], 1)
        self.assertEqual(self.rep["api"]["rate_limit_snapshots"]["rate_limit_primary_max_used_percent"], 12.0)


class CodexCumulative(unittest.TestCase):
    def test_cumulative_repeats_resets_and_last_usage_gap(self):
        code, rep, _ = h.run_json(["analyze", h.CX_CUMULATIVE])
        self.assertEqual(h.schema_errors(rep), [])
        t = totals(rep)
        # segment finals (4000, 2500, 260, 70) + (900, 300, 70, 5)
        self.assertEqual(t["input_uncached"], 4900 - 2800)
        self.assertEqual(t["cache_read"], 2800)
        self.assertEqual(t["output_total"], 330)
        self.assertEqual(t["reasoning"], 75)
        acc = rep["accounting"]["sessions"][0]
        self.assertEqual(acc["method"], "cumulative_total_token_usage")
        self.assertEqual(acc["meta"]["repeated_cumulative_events"], 2)
        self.assertEqual(acc["meta"]["cumulative_segments"], 2)
        chk = {c["field"]: c for c in acc["cross_checks"]}
        self.assertEqual(chk["input_tokens"]["method_value"], 4600)
        self.assertEqual(chk["input_tokens"]["reference_value"], 4900)
        self.assertEqual(chk["output_tokens"]["gap"], 20)
        codes = {w["code"] for w in rep["warnings"]}
        self.assertIn("cumulative_reset", codes)
        self.assertIn("cross_check_gap", codes)
        self.assertEqual(rep["outcomes"]["observed_completed_turns"], 2)


class OpenCodeDatabase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="tl-oc-")
        cls.db = h.build_opencode_db(os.path.join(cls.tmp, "opencode.db"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_totals_reasoning_separate_and_recorded_cost(self):
        code, rep, err = h.run_json(["analyze", self.db, "--session", "ses_root"])
        self.assertEqual(code, 0, err)
        self.assertEqual(h.schema_errors(rep), [])
        self.assertEqual(totals(rep), {
            "records": 5, "input_uncached": 1050, "cache_read": 2500, "cache_write": 300, "output_total": 330,
            "reasoning": 60, "prompt_total": 3850, "processed_total": 4240})
        self.assertEqual(rep["usage"]["totals"]["reasoning_relation"], "separate")
        self.assertEqual(rep["usage"]["totals"]["output_billable"], 390)
        self.assertAlmostEqual(rep["cost"]["recorded"]["total_usd"], 0.0213, places=9)
        est = rep["cost"]["estimate"]
        self.assertAlmostEqual(est["total_usd"], (650 * 2 + 2500 * 0.10 + 300 * 2.5 + 290 * 10) / 1e6, places=12)
        self.assertFalse(est["complete"])
        self.assertIn("deepseek-v4.1-flash-free", est["unpriced_models"])

    def test_cross_checks_subagent_and_events(self):
        code, rep, _ = h.run_json(["analyze", self.db, "--session", "ses_root"])
        chk = [c for c in rep["accounting"]["sessions"][0]["cross_checks"] if c["agent"] == "main" and c["field"] == "input"][0]
        self.assertEqual((chk["method_value"], chk["reference_value"], chk["gap"]), (650, 660, 10))
        agents = {a["agent"]: a for a in rep["usage"]["by_agent"]}
        self.assertEqual(agents["child:ses_child"]["parent"], "main")
        self.assertEqual(len(finding(rep, "duplicate_read")), 1)
        self.assertEqual(rep["api"]["api_errors"], 1)
        self.assertEqual(rep["api"]["retries_observed"], 1)
        self.assertEqual(rep["outcomes"]["observed_completed_turns"], 1)
        self.assertEqual(rep["durations"]["overall"]["wall_clock_s"], 300.0)

    def test_decoy_credential_tables_never_read(self):
        from token_lens_lib import analyze
        from token_lens_lib.adapters.opencode import GuardedConnection
        rep, code, ctx = analyze.run({"paths": [self.db], "session": "ses_root", "provider": "auto",
                                      "deterministic": True, "command": "analyze"})
        statements = ctx.options.get("_sqlite_statements", [])
        self.assertTrue(statements)
        for st in statements:
            low = st.lower()
            self.assertNotIn("credential", low)
            self.assertNotIn("account", low)
            self.assertNotIn("title", low)
        self.assertNotIn(h.CANARY, json.dumps(rep))
        g = GuardedConnection(self.db)
        try:
            import sqlite3
            for sql in ("SELECT token FROM credential", "SELECT access_token FROM account",
                        "SELECT secret FROM control_account", "SELECT title FROM session_v2",
                        "DELETE FROM session_message", "INSERT INTO credential VALUES ('x','y','z')"):
                with self.assertRaises(sqlite3.DatabaseError, msg=sql):
                    g.conn.execute(sql).fetchall()
        finally:
            g.close()

    def test_session_required(self):
        code, out, err = h.run_cli(["analyze", self.db])
        self.assertEqual(code, 2)
        self.assertIn("--session", err)


if __name__ == "__main__":
    unittest.main()
