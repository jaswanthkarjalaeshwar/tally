# Compatibility

Labels: Tested, Specification-compatible, Documented but untested, Partially supported,
Unsupported, Unknown. "Tested" requires an executed runtime test.

## Skill hosts

| Host | Status | Evidence |
|---|---|---|
| Direct CLI, Windows 11, Python 3.14.4 | Tested | Full unittest suite, 2026-12-16 (see PROGRESS.md) |
| Direct CLI, Windows 11, Python 3.13.14 | Tested | Full unittest suite, 2026-12-16 |
| Direct CLI, Linux and macOS, Python 3.10 to 3.14 | Documented but untested | CI matrix defined in `.github/workflows/ci.yml`; CI has not run because the repository has no remote |
| Claude Code | Documented but untested | SKILL.md follows the Agent Skills specification; `tools/validate_skill.py` passes. A headless run was attempted on 2026-12-16 but the standalone CLI (2.1.287) was not logged in and did not recognise the requested model, so no runtime evidence exists yet. Invoke with `/token-lens` |
| OpenAI Codex | Tested | Codex CLI 0.178.0-alpha.5 (bundled with the Codex desktop app), Windows 11, the account's default model (not reported by `codex exec --json`), 2026-12-16. See [runtime tests](docs/evaluation/runtime-tests.md). Codex 0.176+ hides descriptions by default; `$token-lens` invokes explicitly |
| OpenCode | Tested | OpenCode 2.2.7 (`opencode run`, bundled with the desktop app), Windows 11, model `opencode/deepseek-v4.1-flash-free`, 2026-12-16. See [runtime tests](docs/evaluation/runtime-tests.md). `@token-lens` invokes explicitly |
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

Model and provider pricing: see `skills/token-lens/assets/pricing/`.
