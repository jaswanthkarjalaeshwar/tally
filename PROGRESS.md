# PROGRESS

Last updated: 2026-12-16. Version 0.1.0 (unreleased). Branch `main`, no remote.

## Current state

P0 complete: Claude Code, Codex and OpenCode adapters with deduplicated totals; normalized model;
`analyze` (totals by model, agent, turn and session; tools; API errors; durations with critical
path; cache and context; delegation overhead; cost with recorded and estimated kept apart;
outcomes); core findings (duplicate reads, repeated failures, oversized results, loops, plus
repeated queries, large whole-file reads, duplicate subagent tasks, large handoffs, cache expiry,
API errors); JSON and Markdown output; security controls; tests; standalone install; SKILL.md,
references, README, CI file and tools.

## Milestones (commits)

- `8a3a916` core model, input layer, sanitizer, fingerprints
- `15ef08a` adapters, analysis, findings, pricing, CLI, adapter tests
- `5a181ac` security, CLI, standalone, large-trace and unit tests; schema and validator
- `171a753` mutation evaluation
- P0 docs and tools commit (this update)

## Executed tests

- Command (repository root): `python -m unittest discover -s tests -t .`
- 2026-12-16, Windows 11, Python 3.14.4: 59 tests, OK, 1 skipped (symlink test needs symlink
  privilege on Windows).
- 2026-12-16, Windows 11, Python 3.13.14 (`py -3.13`): 59 tests, OK, 1 skipped (same reason).
- Mutation evaluation (run inside the suite): 7 of 7 mutations detected.
- Tools: `validate_skill.py` valid, `security_lint.py` clean, `check_stdlib_only.py` clean,
  `scan_secrets.py` clean, `package_skill.py --check` reproducible on 3.14 and 3.13.
- Large trace: 200,000 lines analyzed in a few seconds inside the suite (bound asserted: 180 s).

## Not executed

- CI workflow (no remote). Linux and macOS runs, Python 3.10 to 3.12.
- Skill activation and workflow evaluations in live agents; baseline and cross-model evaluations.
- The symlink-escape test on Windows (skipped without privilege; runs on POSIX).

## Pending (in order)

1. P1: generic JSON/JSONL adapter with mapping file; `compare`; `simulate`; `forecast`;
   `discover`. Then update SKILL.md and README to mention them.
2. P2: OpenTelemetry GenAI preset.
3. Independent review (mission section 20) has not been performed.

## Decisions

See `docs/architecture/decisions/` (0001 deduplicate at ingestion, 0002 metadata-only default,
0003 SQLite authorizer, 0004 exact model matching).

## Known issues and limitations

- Codex `cache_write_input_tokens` relation to input is inferred (treated as part of non-cached
  input when it fits); Codex `thread_id` sub-thread semantics unverified.
- Claude Code `usage.iterations` relation unverified (cross-checked, warned).
- `opencode export` format is undocumented; parser is defensive and only lightly tested.
- Token figures derived from tool output sizes are approximate (characters / 3 to 4).
- Prices verified 2026-12-16; entries carry no historical effective dates.

## Security findings

None open. Controls and residual risks: `docs/security/threat-model.md`.

## Blockers

None.

## File locations

- Skill: `skills/token-lens/` (entry `scripts/token_lens.py`, package `scripts/token_lens_lib/`)
- Tests: `tests/`; fixtures: `fixtures/` (regenerate with `python tools/make_fixtures.py`)
- Evaluations: `evals/`; tools: `tools/`; docs: `docs/`

## Next recommended action

Implement the P1 items in the order above, keeping the full suite green on both interpreters,
then run an independent review.
