# PROGRESS

Last updated: 2026-12-16. Version 0.1.0 (early release). Branch `main`, published at github.com/jaswanthkarjalaeshwar/token-lens.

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

Release status: an independent review was completed on 2026-12-16
(`docs/review/independent-review-2026-12-16.md`: 0 critical, 1 high, 6 medium, 12 low). The high
and all medium findings are fixed with regression tests (see below). Remaining before a
non-experimental release: a runtime test inside Claude Code (Codex and OpenCode passed on
2026-12-16, see docs/evaluation/runtime-tests.md) and the deferred low findings. CI passed on Ubuntu, macOS and Windows on 2026-12-17.

## Milestones (commits)

- `8a3a916` core model, input layer, sanitizer, fingerprints
- `15ef08a` adapters, analysis, findings, pricing, CLI, adapter tests
- `5a181ac` security, CLI, standalone, large-trace and unit tests; schema and validator
- `171a753` mutation evaluation
- `a6f05cf` P0 complete: SKILL.md, references, README, docs, tools, CI workflow, evaluations
- `7235348` P1: generic adapter, OTel preset, compare, simulate, forecast, discover
- `1080c42` identifier sanitization at ingestion; Markdown escaping (found by a new test)
- `52c2d79` progress, changelog, threat model and status notes
- `43e4454` independent review report
- `604bb8d` review fixes (H1, M1 to M6, L1 to L3, L6, L9, L10) with regression tests
- `52bfa8c` re-verification fixes (R-H1, R-L1)
- `6ee596d` final-check fix (R2-M1)

## Review findings (2026-12-16) and status

| Id | Finding | Status |
|---|---|---|
| H1 | Redaction missed assignment-style, flag, Basic and glued secrets | Fixed; `tests/test_review_regressions.py::H1Redaction` |
| M1 | Missing Codex cumulative fields reported as 0 | Fixed (unknown stays null) |
| M2 | Long-context tier applied to combined Codex increments | Fixed (standard price plus `total_usd_high`, warning) |
| M3 | Partial `token_usage_record` coverage understated totals | Fixed (cumulative fallback, partial status, warning) |
| M4 | Unknown counts priced as zero while "complete" | Fixed (incomplete, lower bound, Markdown note) |
| M5 | Same trace twice doubled tool statistics | Fixed (path and content dedupe; tool calls once per id) |
| M6 | Missing tests | Fixed (17 regression tests incl. resumed, interrupted, junction escape) |
| L1 | Single-field dip treated as reset | Fixed |
| L2 | Lines with and without requestId counted twice | Fixed (key on message.id) |
| L3 | `rg`/`grep` exit 1 counted as error | Fixed |
| L4 | Resumed copies duplicate tool calls and timeline | Partly fixed: tool calls deduped by id. Deferred: prompt and timeline events of resumed copies that carry new uuids can still repeat; the resumed-file format is not covered by the verified trace facts (`docs/research/trace-formats.md`) |
| L5 | Codex discover lists other projects without `--match-cwd` | Deferred by decision (ADR 0005 keeps discover metadata-only by default; the report says so) |
| L6 | compare/forecast opened refused paths | Fixed |
| L7 | Named symlinked inputs are followed | Documented (explicitly named input is user intent; credential check on given and resolved path). Refusing links deferred |
| L8 | Authorizer does not see `JOIN ... USING` columns | Documented (guards the fixed queries; not a general sandbox) |
| L9 | Package hash differed between Python builds | Fixed (stored entries; same hash on 3.13 and 3.14) |
| L10 | Tool waits excluded from active time without a separate figure | Fixed (`tool_wait_s`) |
| L11 | Memory about 1.5 KB per event | Partly fixed: default `--max-events` 1,000,000 and documented; a lower-memory event store is deferred |
| R-H1 | Re-verification: escaped JSON, `curl -u`, XML, `=>`, Azure keys, `--client-secret VALUE`, `sshpass -p` and a glued `sk-proj-` id still leaked | Fixed structurally: key-name redaction of tool inputs before serialization, extended value patterns, hashed secret-like identifiers; `tests/test_review_regressions.py::RH1Redaction` |
| R-L1 | Over-redaction ("basic operations", "author=") | Fixed |
| R2-M1 | Final check: split argv flag values, name/value env pairs, `.netrc` lines leaked in content mode | Fixed; `tests/test_review_regressions.py::R2M1Redaction` |
| L12 | README excerpt edited; threat model understated; OpenCode source reference imprecise | Fixed README and threat model; OpenCode reference now names files and branch, but the commit was not recorded at the time, so re-verification against a pinned commit is deferred |

## Executed tests

- Command (repository root): `python -m unittest discover -s tests -t .`
- 2026-12-16 (after re-verification fixes), Windows 11, Python 3.14.4: 100 tests, OK, 1 skipped.
- 2026-12-16 (after re-verification fixes), Windows 11, Python 3.13.14
  (`py -3.13 -m unittest discover -s tests -t .`): 100 tests, OK, 1 skipped.
- Skipped test: POSIX symlink escape of a subagent file (needs symlink privilege on Windows). The
  equivalent junction-escape test runs on Windows and passes.
- Mutation evaluation (inside the suite and `python evals/mutation/run_mutations.py`): 7 of 7
  detected (duplicate line, duplicate record with new uuid, duplicate Codex record, incremental
  field made cumulative, changed price, removed error flags, removed intervening write).
- Tools: `validate_skill.py` valid; `security_lint.py`, `check_stdlib_only.py`,
  `scan_secrets.py` clean; `package_skill.py --check` reproducible, and the same hash
  (`1a44ffc8...`) on 3.14 and 3.13.
- Large trace: 200,000 lines analyzed inside the suite (bound asserted: 180 s; observed a few
  seconds).

## Not executed

- None for CI: the first GitHub Actions run (49939020433) passed every job.
- Activation, workflow, adversarial agent-level, baseline and cross-model evaluations
  (`evals/`); no improvement claims are made.

## Pending (prioritized)

1. Deferred review items L4, L5, L7, L11 and the pinned OpenCode source check (L12).
2. Headless runtime test of the skill in Claude Code (needs a logged-in CLI). Codex 0.178 and
   OpenCode 2.2.7 passed on 2026-12-16 (docs/evaluation/runtime-tests.md).
3. Confirm unverified semantics (Codex `cache_write_input_tokens`, Codex thread ids, Claude Code
   `usage.iterations`, `opencode export` shape) against new probes or official sources.
4. OTel preset: verify attribute semantics against the GenAI semantic conventions.

## Release preparation (2026-12-16)

- License changed to MIT (`LICENSE`, `skills/token-lens/LICENSE.txt`, SKILL.md frontmatter,
  `tools/validate_skill.py`).
- README rewritten for technical and non-technical readers; it passes the plain-punctuation
  style check.
- Verified trace facts moved into `docs/research/trace-formats.md`; build-process references
  removed from code comments and docs.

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
- Fixed (review H1): redaction gaps for assignment-style, flag, Basic-auth and glued secrets.
- Fixed (re-verification R-H1): structured key-name redaction before serialization, more value
  shapes, hashed secret-like identifiers. Residual risk: content mode can still show a secret that
  has no recognizable key or shape; the metadata-only default writes no message or tool text.
- Open: none known. Residual risks: `docs/security/threat-model.md`.

## Blockers

None.

## File locations

- Skill: `skills/token-lens/` (entry `scripts/token_lens.py`, package `scripts/token_lens_lib/`,
  schema `assets/schemas/report.schema.json`, prices `assets/pricing/`)
- Tests `tests/`; fixtures `fixtures/` (regenerate: `python tools/make_fixtures.py`); evaluations
  `evals/`; tools `tools/`; docs `docs/`; plugin manifest `.claude-plugin/marketplace.json`

## Next recommended action

Run the Claude Code runtime test once the standalone CLI is logged in (`claude auth login`) and
record it in COMPATIBILITY.md and docs/evaluation/runtime-tests.md; then address the deferred low
findings.
