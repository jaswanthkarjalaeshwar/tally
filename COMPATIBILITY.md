# Compatibility

Labels: Tested, Specification-compatible, Documented but untested, Partially supported,
Unsupported, Unknown. "Tested" requires an executed runtime test.

## Skill hosts

| Host | Status | Evidence |
|---|---|---|
| Direct CLI, Windows 11, Python 3.14.4 | Tested | Full unittest suite, 2026-12-16 (see PROGRESS.md) |
| Direct CLI, Windows 11, Python 3.13.14 | Tested | Full unittest suite, 2026-12-16 |
| Direct CLI, Ubuntu (Python 3.10, 3.12, 3.14), macOS and Windows (Python 3.13) | Tested | GitHub Actions CI run 49939020433 on 2026-12-17: lint, tests and packaging all passed |
| Claude Code | Install tested, no live run | SKILL.md follows the Agent Skills specification; folder `.claude/skills/`, `/tally` invokes it by name. Installing it from GitHub as a plugin works and Claude Code lists the skill (version 2.1.287, 2026-12-24). No live run yet: its command line was not logged in on the test machine |
| OpenAI Codex | Tested | CLI 0.180.0-alpha.5.1, Windows 11, account default model, 2026-12-23. Picked by itself in 2 of 2 runs; `$tally` invokes it by name. Folder `.agents/skills/`. [Live tests](docs/evaluation/runtime-tests.md) |
| OpenCode | Tested | 2.2.7, Windows 11, `opencode/deepseek-v4.1-flash-free` and `opencode/big-pickle` (OpenCode switched during the run), 2026-12-23. Picked by itself; `@tally` invokes it by name. Reads `.opencode/skills/`, `.claude/skills/` and `.agents/skills/`. [Live tests](docs/evaluation/runtime-tests.md) |
| Other Agent Skills hosts | Specification-compatible (untested) | Portable frontmatter only |

## Trace formats

| Format | Status | Notes |
|---|---|---|
| Claude Code JSONL (CLI 2.1.x) and subagent files | Tested on synthetic fixtures | Built from metadata-only probes of CLI 2.1.335 and 2.1.347 |
| Codex rollout JSONL with `token_usage_record` | Tested on synthetic fixtures | Format has no official documentation |
| Codex rollout JSONL with cumulative `token_count` only | Tested on synthetic fixtures | |
| OpenCode SQLite (`session_v2` schema) | Tested on a database built in the test | Token and cost semantics read from OpenCode source (anomalyco/opencode, branch dev, 2026-12-16; commit not recorded, not reproducible offline) |
| `opencode export` JSON | Partially supported | Undocumented upstream; defensive parser |
| Pi, T3 Code, other agents | Unsupported | Out of scope |

Model and provider pricing: see `skills/tally/assets/pricing/`.
