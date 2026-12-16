# Roadmap

Priorities, highest first. Nothing here is implemented unless CHANGELOG.md says so.

1. Runtime tests of the skill inside Claude Code, Codex and OpenCode (activation and workflow
   evaluations in `evals/` are written but not executed).
2. Confirm unverified format semantics: Codex `cache_write_input_tokens`, Codex sub-thread ids,
   Claude Code `usage.iterations`, `opencode export` shape.
3. OpenTelemetry GenAI ingestion beyond the experimental preset.
4. Per-tool token attribution using provider-reported request boundaries.
5. Price table refresh tooling that diffs against official pages (manual today).
