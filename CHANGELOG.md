# Changelog

All notable changes are documented here. The format follows Keep a Changelog; versions follow
Semantic Versioning.

## [0.1.0] - Unreleased

### Added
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

### Security
- Identifiers read from traces (model, session, agent and tool names, entry types) are sanitized
  and secret-redacted at ingestion; Markdown output escapes trace-derived free text.
