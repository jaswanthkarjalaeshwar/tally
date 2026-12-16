# Inefficiency rules and severity

All findings have `basis: derived`. `method` is `rule` for exact checks and `heuristic` where
judgment is involved. Each finding lists evidence ids (at most 8) that resolve to trace events.
At most 25 findings per category are listed; the rest are counted in coverage notes.

| Category | Rule | Not flagged |
|---|---|---|
| `duplicate_read` | Same agent reads the same path and range again with no intervening successful write to that path. Confidence high when the result fingerprints match, medium when unknown, low when a shell or unknown-effect tool ran in between. | Re-reads after a write (verification), reads with changed content, reads after a compaction |
| `repeated_query` | Identical search, web, shell or MCP call (same tool and input fingerprint) with no intervening write; shell calls need two or more repeats and no other shell call in between. | Calls whose results differ, failed calls |
| `repeated_tool_failure` | The identical call failed two or more times, or one tool failed three or more times in a row. | Single failures; exit status 1 of `rg`, `grep`, `diff`, `cmp` and `test` in Codex (no match or difference, not an error) |
| `oversized_tool_result` | A result of at least `--oversized-chars` characters (default 50,000). | |
| `full_file_read_large` | A whole-file read (no offset or limit) of at least `--large-read-chars` (default 20,000) and below the oversized threshold. | Ranged reads |
| `loop` | A cycle of 1 to 3 calls repeated three or more times in a row with identical tool, input fingerprint, error flag and result fingerprint (no observable state change). | Edit and test iteration (inputs or results change); single-read repeats (covered by `duplicate_read`) |
| `duplicate_subagent_task` | Identical delegation prompt fingerprints; with `--content-analysis`, word-shingle similarity of at least 0.80 (low confidence). | |
| `large_handoff` | Delegation prompt or returned result of at least `--large-handoff-chars` (default 20,000). | |
| `cache_expiry` | Likely cache expiry after idle gaps (see accounting.md), inferred. | |
| `api_errors` | API errors and rate-limit rejections recorded in the trace (info). | |

## Severity rubric

Token-based categories use the low end of the approximate token estimate (characters / 4):
high at 50,000 tokens or more, medium at 10,000, otherwise low. A low-confidence duplicate read
is always low. Count-based categories (failures, loops): medium at 5 occurrences, high at 10.
`api_errors` is info. Severity is a prioritization aid, not a probability.

## Impact figures

- `repeated_tokens_approx` is the size of the repeated results as a token range.
- `carried_tokens_approx` estimates how many tokens those results added to later requests of the
  same agent before the next compaction (as cached or uncached input). It is an upper-bound style
  estimate, not an observed saving.
- Recommendations (`next_actions`) are advisory. Savings estimates belong to `simulate`, which
  labels them as counterfactual.
