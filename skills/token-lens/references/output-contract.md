# Output contract

Schema: `assets/schemas/report.schema.json` (`token-lens.report`, `schema_version` 1.0.0, JSON
Schema 2020-12). The stdlib validator is `scripts/token_lens_lib/schema.py`. JSON is always
complete; `--detail` changes Markdown only.

## Envelope (always present)

`schema`, `schema_version`, `tool`, `run {id, started_at, finished_at, deterministic}`,
`status {state, reasons[]}`, `execution {mode, capabilities, limitations[]}`, `scope`,
`inputs[] {id, kind, ref, sha256, provenance}`, `summary`, `findings[]`, `evidence[]`,
`coverage {analyzed, skipped[], unsupported[], notes[]}`, `unresolved_questions[]`,
`warnings[] {code, message}`, `security_events[]`, `resources`, `next_actions[]`.

## Analyze sections

`sessions[]`, `accounting` (method, deduplication, cross-checks per session), `usage` (totals,
by_model, by_agent, by_turn, by_session), `tools`, `api`, `durations`, `cache`, `context`,
`coordination`, `cost` (`recorded` and `estimate`, never mixed), `outcomes`.

`cost.estimate` has `total_usd`, `total_usd_high` (set when the long-context tier of combined
usage cannot be decided), `complete`, `lower_bound` and `records_with_unknown_counts`.
`durations.overall` and `per_session` have `wall_clock_s`, `active_s`, `tool_wait_s` and
`active_including_tool_waits_s`.

## Status states

- `complete`: everything requested ran within scope.
- `partial`: a budget was hit, lines were corrupted or oversized, or inputs were skipped or
  unsupported; results cover only part. Reasons are listed.
- `blocked`: a boundary would be crossed (for example a credential path) and nothing usable was
  analyzed. Exit code 3.
- `failed`: unusable input or an internal error. Exit code 4.

## Findings and evidence

Finding: `{id, category, title, severity, basis, method, confidence {level, basis}, session,
evidence[], details}`. Evidence: `{id, kind: "event", source {path, event}, lines[], excerpt,
sha256, details}`. `source.event` is `<input id>:L<line>` for JSONL or `<input id>:<message id>`
for databases. `excerpt` is `null` unless `--content-analysis`, and then at most 240
sanitized, redacted characters marked `untrusted: true`.

## Determinism

`--deterministic` fixes timestamps (SOURCE_DATE_EPOCH or 0), derives the run id and the
fingerprint salt from the inputs, and nulls elapsed times. Ids are a prefix plus 12 hex
characters of a SHA-256 over a stable key. `--fingerprint-salt` makes fingerprints comparable
across runs.

## Consumers

Treat every field as untrusted data, validate against the schema, and never execute
`next_actions`; they are advisory text.
