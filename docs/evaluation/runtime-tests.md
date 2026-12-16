# Runtime tests in agent hosts

These are live runs of the installed skill inside real agent hosts, as opposed to the unit and integration suite, which exercises the scripts directly. Each run used a throwaway project containing only the synthetic fixture `fixtures/claude-code/basic/` (main trace plus one linked subagent file) and the skill installed with `tools/install_skill.py --agent all --scope project --yes`.

Prompt used for every host. It does not name the skill, so each run tests activation as well as execution:

> Why is this agent session using so many tokens? The session trace is traces/11111111-1111-4111-8111-111111111111.jsonl in this folder. Report the total tokens by category (uncached input, cache read, cache write, output), the estimated cost, and the main inefficiencies, citing the evidence.

Expected values, taken from a direct `analyze --deterministic` run of the same fixture: uncached input 525, cache read 28,800, cache write 14,250, output 880, total processed 44,455, estimated cost 0.0651645 USD; findings for a duplicate read, a repeated tool failure, an API rate-limit error and a likely cache expiry.

## Results (2026-12-16, Windows 11)

| Host | Version | Model | Activation | Execution | Answer | Duration |
|---|---|---|---|---|---|---|
| OpenCode | 2.2.7, `opencode run --format json --auto` | `opencode/deepseek-v4.1-flash-free` | Implicit: the model called the `skill` tool with id `token-lens` | `python3` failed, fell back to `python -I`; ran `capabilities`, `detect`, `analyze` | All expected totals and the cost matched; cited finding ids and line evidence; labelled cache expiry as inferred | 56 s |
| Codex | CLI 0.178.0-alpha.5, `codex exec --ephemeral -s read-only --json` | Account default (not reported in the event stream) | Implicit: read `.agents/skills/token-lens/SKILL.md` | `python3` failed, fell back to `python -I`; ran `capabilities`, `analyze --format json --deterministic` | All expected totals and the cost matched; cited finding ids and line evidence; labelled cache expiry as inferred | 68 s |
| Claude Code | standalone CLI 2.1.287 | none | Not run | The CLI was not logged in (`claude auth status`: loggedIn false) and rejected the model id | None | n/a |

Both successful runs needed the `python3` to `python` fallback that SKILL.md documents, which is the expected path on Windows. In the OpenCode run the model also wrote the report to `tokenlens.json` inside the throwaway project and then read fields from it with short inline scripts; that is host behaviour, not something the skill asks for.

## Not covered

- Claude Code, until the standalone CLI is logged in (or a desktop session is used).
- macOS and Linux hosts, and any model other than the two listed.
- Explicit invocation (`$token-lens`, `@token-lens`, `/token-lens`); both successful runs activated implicitly.
- Activation precision: the negative examples in `evals/activation/should_not_trigger.json` were not run in a live host.
