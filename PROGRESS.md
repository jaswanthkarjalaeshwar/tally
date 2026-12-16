# PROGRESS

Last updated: 2026-12-16. Version 0.1.0 (unreleased, experimental). Branch `main`, no remote.

## Current state

P0 and P1 implemented and tested. P2: the OpenTelemetry GenAI preset exists as an experimental
path with one test.

- Adapters: Claude Code (main plus linked subagents), Codex (per-response records or cumulative
  counters with repeat and reset handling), OpenCode SQLite (read-only, allowlist authorizer),
  `opencode export` JSON (defensive), generic JSON/JSONL with a mapping file, OTel GenAI preset.
- Commands: `capabilities`, `detect`, `analyze`, `compare`, `simulate`, `forecast`, `discover`,
  `pricing show|validate`.
- `analyze`: deduplicated totals by model, agent, turn and session; tools, errors and retries;
  wall clock, active time, per-agent time, critical path; cache effectiveness and likely expiry;
  context growth and compaction; delegation overhead; recorded versus estimated cost; tokens per
  completed turn and per verified outcome; findings with evidence; advisory recommendations.

Release status: not release-ready under mission section 21. Missing: independent review (item
11) and runtime tests inside Claude Code, Codex and OpenCode. Everything else in section 21 is
met with test evidence below.

## Milestones (commits)

- `8a3a916` core model, input layer, sanitizer, fingerprints
- `15ef08a` adapters, analysis, findings, pricing, CLI, adapter tests
- `5a181ac` security, CLI, standalone, large-trace and unit tests; schema and validator
- `171a753` mutation evaluation
- `a6f05cf` P0 complete: SKILL.md, references, README, docs, tools, CI workflow, evaluations
- `7235348` P1: generic adapter, OTel preset, compare, simulate, forecast, discover
- `1080c42` identifier sanitization at ingestion; Markdown escaping (found by a new test)
- final docs commit (this update)

## Executed tests

- Command (repository root): `python -m unittest discover -s tests -t .`
- 2026-12-16, Windows 11, Python 3.14.4: 75 tests, OK, 1 skipped.
- 2026-12-16, Windows 11, Python 3.13.14 (`py -3.13 -m unittest discover -s tests -t .`): 75
  tests, OK, 1 skipped.
- Skipped test: symlink escape of a subagent file (needs symlink privilege on Windows; runs on
  POSIX).
- Mutation evaluation (inside the suite and `python evals/mutation/run_mutations.py`): 7 of 7
  detected (duplicate line, duplicate record with new uuid, duplicate Codex record, incremental
  field made cumulative, changed price, removed error flags, removed intervening write).
- Tools: `validate_skill.py` valid; `security_lint.py`, `check_stdlib_only.py`,
  `scan_secrets.py` clean; `package_skill.py --check` reproducible on 3.14 and 3.13.
- Large trace: 200,000 lines analyzed inside the suite (bound asserted: 180 s; observed a few
  seconds).

## Not executed

- CI (no remote): Linux, macOS, Python 3.10 to 3.12.
- Activation, workflow, adversarial agent-level, baseline and cross-model evaluations
  (`evals/`); no improvement claims are made.
- Independent review by a separate reviewer.

## Pending (prioritized)

1. Independent review (correctness, security, portability, documentation) of the actual code
   and tests; fix findings.
2. Headless runtime tests of the skill in Claude Code, Codex and OpenCode; update
   COMPATIBILITY.md with versions, model and date.
3. Confirm unverified semantics (Codex `cache_write_input_tokens`, Codex thread ids, Claude Code
   `usage.iterations`, `opencode export` shape) against new probes or official sources.
4. OTel preset: verify attribute semantics against the GenAI semantic conventions.

## Decisions

`docs/architecture/decisions/`: 0001 deduplicate at ingestion, 0002 metadata-only default, 0003
SQLite authorizer, 0004 exact model matching and unknown prices, 0005 discover metadata-only with
the opt-in Codex `--match-cwd` read.

## Known issues and limitations

- Codex: `cache_write_input_tokens` treated as part of non-cached input when it fits (inferred);
  `thread_id` sub-threads become agents (semantics unverified); a resumed rollout that continues
  a counter from another file without replaying it is double counted when both files are
  analyzed (documented in accounting.md).
- Claude Code: `usage.iterations` relation unverified (cross-checked and warned).
- Token figures from tool output sizes are approximate (characters / 3 to 4).
- Prices verified 2026-12-16 without historical effective dates; entries are treated as valid
  for 90 days either side; Bedrock or Vertex ids are priced at first-party rates.
- Generic adapter tool calls carry no result fingerprints, so duplicate-read and loop rules do
  not apply to them.

## Security findings

- Fixed (1080c42): trace-derived identifiers could carry secret-like strings or markup into JSON
  and Markdown reports. Now sanitized and redacted at ingestion; Markdown free text escaped;
  regression test `tests/test_security.py::HostileNames`.
- Open: none known. Residual risks: `docs/security/threat-model.md`.

## Blockers

None.

## File locations

- Skill: `skills/token-lens/` (entry `scripts/token_lens.py`, package `scripts/token_lens_lib/`,
  schema `assets/schemas/report.schema.json`, prices `assets/pricing/`)
- Tests `tests/`; fixtures `fixtures/` (regenerate: `python tools/make_fixtures.py`); evaluations
  `evals/`; tools `tools/`; docs `docs/`; plugin manifest `.claude-plugin/marketplace.json`

## Next recommended action

Run an independent review against the actual artifacts (start with `analysis.py`,
`findings.py`, `adapters/codex.py` and `adapters/opencode.py`), then the agent-host runtime
tests.
