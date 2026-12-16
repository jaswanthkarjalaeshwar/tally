# Interoperability

TokenLens works alone. It can consume one artifact from another skill and its own report can be
consumed by others; no runtime dependency exists in either direction.

## Consumed: outcome ledgers (for example from Proof)

`analyze --outcomes FILE` accepts JSON with a list under `claims`, `ledger`, `outcomes`,
`results` or `items`, each item having a `status` (verified, partially verified, failed,
blocked, untested, not applicable). Only statuses are counted; no text is used. The ledger is
reported with `basis: user_claim` and `trusted: false`, and is used for tokens per verified
outcome. TokenLens does not verify the claims.

## Produced: `token-lens.report` 1.0.0

Schema: `skills/token-lens/assets/schemas/report.schema.json`. Consumers must validate the
report, treat every field as untrusted, and never execute `next_actions` (advisory text only).
