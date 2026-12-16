"""Mutation evaluation: inject controlled defects into fixtures and check they are detected.

Each mutation copies a fixture, changes it, runs `analyze` in-process and
checks an expected effect. Exit status 0 means every mutation was detected.
Executed by tests/test_mutation.py. Run directly: python evals/mutation/run_mutations.py
"""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "skills", "token-lens", "scripts"))

from token_lens_lib import cli  # noqa: E402

FIX = os.path.join(ROOT, "fixtures")
CC_SID = "11111111-1111-4111-8111-111111111111"
CC_DIR = os.path.join(FIX, "claude-code", "basic")
CX = os.path.join(FIX, "codex", "records", "rollout-2026-12-02T09-00-00-22222222-2222-4222-8222-222222222222.jsonl")
PRICES = os.path.join(ROOT, "skills", "token-lens", "assets", "pricing", "anthropic.json")


def analyze(args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = cli.main(["analyze"] + args + ["--format", "json", "--deterministic"])
    return code, json.loads(out.getvalue())


def read_lines(path):
    with open(path, encoding="utf-8") as fh:
        return [json.loads(x) for x in fh if x.strip()]


def write_lines(path, rows):
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")


def copy_cc(tmp):
    dest = os.path.join(tmp, "cc")
    shutil.copytree(CC_DIR, dest)
    return os.path.join(dest, CC_SID + ".jsonl")


def totals(rep):
    t = rep["usage"]["totals"]
    return (t["input_uncached"], t["cache_read"], t["cache_write"], t["output_total"])


def m_duplicate_line(tmp, base):
    path = copy_cc(tmp)
    rows = read_lines(path)
    idx = next(i for i, r in enumerate(rows) if r.get("type") == "assistant")
    rows.insert(idx + 1, dict(rows[idx]))
    write_lines(path, rows)
    _, rep = analyze([path])
    codes = {w["code"] for w in rep["warnings"]}
    return totals(rep) == base and "duplicate_event_lines" in codes, "totals unchanged and duplicate reported"


def m_duplicate_record_new_uuid(tmp, base):
    path = copy_cc(tmp)
    rows = read_lines(path)
    idx = next(i for i, r in enumerate(rows) if r.get("type") == "assistant")
    dup = dict(rows[idx])
    dup["uuid"] = "mutated-uuid"
    rows.insert(idx + 1, dup)
    write_lines(path, rows)
    _, rep = analyze([path])
    acc = rep["accounting"]["sessions"][0]
    return totals(rep) == base and acc["duplicates_same_input"] == 4, "totals unchanged and dedupe count rises"


def m_codex_duplicate_record(tmp, base_cx):
    path = os.path.join(tmp, os.path.basename(CX))
    rows = read_lines(CX)
    rec = next(r for r in rows if r["type"] == "token_usage_record")
    rows.append(rec)
    write_lines(path, rows)
    _, rep = analyze([path])
    codes = {w["code"] for w in rep["warnings"]}
    return totals(rep) == base_cx and "duplicate_usage_record" in codes, "codex totals unchanged and duplicate reported"


def m_incremental_to_cumulative(tmp, base):
    path = copy_cc(tmp)
    rows = read_lines(path)
    running = 0
    seen = {}
    for r in rows:
        if r.get("type") == "assistant" and r.get("message", {}).get("model") != "<synthetic>":
            key = r["message"]["id"]
            if key not in seen:
                running += r["message"]["usage"]["output_tokens"] + 500
                seen[key] = running
            r["message"]["usage"]["output_tokens"] = seen[key]
    write_lines(path, rows)
    _, rep = analyze([path, "--no-subagents"])
    codes = {w["code"] for w in rep["warnings"]}
    return "suspected_cumulative_usage" in codes, "running totals in an incremental field are warned about"


def m_price_change(tmp, base_cost):
    with open(PRICES, encoding="utf-8") as fh:
        doc = json.load(fh)
    for m in doc["models"]:
        if m["model"] == "claude-opus-5-5":
            m["prices"]["input"] = 40
    path = os.path.join(tmp, "prices.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
    _, rep = analyze([os.path.join(CC_DIR, CC_SID + ".jsonl"), "--pricing", path, "--pricing",
                      os.path.join(os.path.dirname(PRICES), "openai.json")])
    new = rep["cost"]["estimate"]["total_usd"]
    return new is not None and abs(new - base_cost) > 1e-9, "a changed price changes the estimate"


def m_drop_error_flag(tmp, base):
    path = copy_cc(tmp)
    rows = read_lines(path)
    for r in rows:
        content = r.get("message", {}).get("content")
        if isinstance(content, list):
            for b in content:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    b["is_error"] = False
    write_lines(path, rows)
    _, rep = analyze([path])
    cats = {f["category"] for f in rep["findings"]}
    return "repeated_tool_failure" not in cats and rep["tools"]["errors"] == 0, "removing error flags changes findings"


def m_remove_write(tmp, base):
    path = copy_cc(tmp)
    rows = read_lines(path)
    rows = [r for r in rows if not any(isinstance(b, dict) and b.get("name") == "Edit"
                                       for b in (r.get("message", {}).get("content") or []) if isinstance(b, dict))]
    write_lines(path, rows)
    _, rep = analyze([path])
    dup = [f for f in rep["findings"] if f["category"] == "duplicate_read"]
    return bool(dup) and dup[0]["details"]["repeat_reads"] >= 1 and \
        rep["accounting"]["sessions"][0]["counters"]["rereads_after_write"] == 0, \
        "without the intervening write the re-read is no longer legitimate"


def main():
    tmp_root = tempfile.mkdtemp(prefix="tl-mut-")
    results = []
    try:
        _, base_rep = analyze([os.path.join(CC_DIR, CC_SID + ".jsonl")])
        base = totals(base_rep)
        base_cost = base_rep["cost"]["estimate"]["total_usd"]
        _, cx_rep = analyze([CX])
        base_cx = totals(cx_rep)
        cases = [
            ("duplicate_usage_line", lambda t: m_duplicate_line(t, base)),
            ("duplicate_usage_record_new_uuid", lambda t: m_duplicate_record_new_uuid(t, base)),
            ("codex_duplicate_token_usage_record", lambda t: m_codex_duplicate_record(t, base_cx)),
            ("incremental_field_made_cumulative", lambda t: m_incremental_to_cumulative(t, base)),
            ("price_changed_metadata_unchanged", lambda t: m_price_change(t, base_cost)),
            ("tool_error_flags_removed", lambda t: m_drop_error_flag(t, base)),
            ("intervening_write_removed", lambda t: m_remove_write(t, base)),
        ]
        for name, fn in cases:
            d = tempfile.mkdtemp(dir=tmp_root)
            ok, expectation = fn(d)
            results.append({"mutation": name, "detected": bool(ok), "expectation": expectation})
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)
    print(json.dumps({"mutations": results, "detected": sum(r["detected"] for r in results),
                      "total": len(results)}, indent=2))
    return 0 if all(r["detected"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
