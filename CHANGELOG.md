# Changelog

All notable changes are documented here. The format follows Keep a Changelog; versions follow
Semantic Versioning.

## [0.1.0] - Unreleased

The skill, its folder, its command and the repository are now called tally. Report schema names changed with it.

Licensed under the MIT license.

### Added
- README rewritten so that newcomers and technical readers both find their way. A test keeps its example equal to what the tool prints.
- Adapters: Claude Code (main transcript plus linked subagents), Codex rollouts (per-response
  records or cumulative counters), OpenCode SQLite (read-only, allowlist authorizer) and
  `opencode export` JSON (experimental).
- `analyze`: deduplicated totals by model, agent, turn and session; tool statistics, API errors
  and retries; wall clock, active time, per-agent time and critical path; cache effectiveness and
  likely cache expiry; context growth and compaction; delegation overhead; API-equivalent cost
  estimates beside recorded cost; tokens per completed turn and per verified outcome.
- Findings with evidence: duplicate reads, repeated queries, repeated tool failures, oversized
  results, large whole-file reads, loops, duplicate subagent tasks, large handoffs, cache expiry,
  API errors. Advisory recommendations.
- Commands: `capabilities`, `detect`, `analyze`, `pricing show|validate`, `compare`, `simulate`,
  `forecast`, `discover`.
- Generic JSON/JSONL adapter driven by a mapping file with declared semantics; experimental
  OpenTelemetry GenAI preset.
- Bundled price tables for Anthropic and OpenAI models verified on 2026-12-16.
- Versioned JSON report schema with a stdlib validator; Markdown summaries.
- Tests, mutation evaluation, repository tools and CI workflow.

### Fixed (independent review, 2026-12-16)
- Secret redaction now covers assignments whose key ends in a secret word (`DB_PASSWORD=`,
  `AWS_SECRET_ACCESS_KEY=`, JSON `"password":`), `--password` flags, mysql `-p`, Basic auth and
  tokens glued to preceding text (H1).
- Codex: fields missing from cumulative totals stay unknown instead of zero (M1); a dip in one
  field is no longer a reset (L1); `rg`, `grep`, `diff`, `cmp` and `test` exit status 1 is not an
  error (L3); when per-response records cover only part of the cumulative usage, totals use the
  cumulative counters and the report is partial (M3).
- Pricing: the long-context tier is applied only to single requests; combined increments get a
  range (`total_usd_high`) and a warning (M2). Unknown token counts make the estimate incomplete
  and are marked in Markdown (M4).
- Inputs given twice or with identical content are read once, and tool calls are counted once per
  id across inputs (M5, part of L4). Claude Code usage is keyed on `message.id` (L2).
- `compare` and `forecast` apply boundary checks before opening a file (L6). Package zips are
  stored uncompressed so hashes match across Python builds (L9). Waits on pending tool calls are
  reported as `tool_wait_s` (L10). Default `--max-events` lowered to 1,000,000 (L11).
- Regression tests for every item, including resumed and interrupted sessions and a junction
  escape test that runs on Windows (M6).
- Re-verification (R-H1): tool inputs, delegation prompts and error samples are redacted by key
  name before serialization; value patterns now cover escaped JSON, `=>`, XML elements, Azure
  `AccountKey=`/`SharedAccessKey=`, connection-string `Password=`, `curl -u`/`--user`,
  `sshpass -p`, `--client-secret VALUE`, quoted passphrases and glued `sk-proj-` keys; secret-like
  identifiers are printed as a short hash. Fewer false positives ("basic operations",
  "author=", numeric token counts) (R-L1).
- Final check (R2-M1): secret flags whose value is the next argv element, name/value pairs with a
  secret-like name (JSON, YAML) and `.netrc` lines are redacted.

### Security
- Identifiers read from traces (model, session, agent and tool names, entry types) are sanitized
  and secret-redacted at ingestion; Markdown output escapes trace-derived free text.
