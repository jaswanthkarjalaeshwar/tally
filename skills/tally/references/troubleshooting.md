# Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `could not detect the trace format` (exit 4) | Pass `--provider claude-code`, `codex` or `opencode`, or a `--mapping` file for generic JSON. Run `detect <file>` to see what was recognized. |
| `OpenCode databases hold many sessions; pass --session ID` (exit 2) | The message lists recent root session ids. Re-run with `--session <id>`. |
| `refused input ... credential store` (exit 3) | The path is inside a credential location or is a `.env` file. Copy the trace elsewhere only if it is genuinely a trace. |
| `input is a directory` (exit 2) | Name session files explicitly. |
| `output exists` (exit 2) | Add `--overwrite` or choose another path. |
| Status `partial` | See `status.reasons`: corrupted lines, oversized lines (`--max-line-bytes`), skipped inputs, incomplete Codex records or budgets (`--max-events`, `--timeout`). |
| High memory use on huge traces | Normalized events take about 1.5 KB each; the default `--max-events 1000000` keeps the run near 1.5 GB. Lower it, or split the trace. |
| Cost `unknown` | The model is not in the price tables. Supply a table with `--pricing`. |
| `cross_check_gap` warning | Two independent totals disagree by 1% or more; both values are in `accounting.sessions[].cross_checks`. Report both. |
| `suspected_cumulative_usage` | Output counts only grow; a per-request field may hold running totals. Verify the input before relying on totals. |
| `sqlite_immutable` warning | The read-only open failed (locking); the database was read as an immutable snapshot that may be slightly stale. |
| Python not found | Try `python3`, `python`, then `py -3`. Python 3.10 or newer is required. |
