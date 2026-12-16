# Accounting methodology

How TokenLens turns provider traces into totals without double counting. Every rule here is
implemented in `scripts/token_lens_lib/` and covered by fixtures with hand-computed totals.

## Normalized usage fields

| Field | Meaning |
|---|---|
| `input_uncached` | prompt tokens neither read from nor written to a cache |
| `cache_read` | prompt tokens served from a cache |
| `cache_write` | prompt tokens written to a cache; `null` when the provider does not report writes |
| `cache_write_5m`, `cache_write_1h` | Anthropic TTL breakdown of `cache_write` (a detail, never added) |
| `output_total` | output tokens as the provider reports them |
| `reasoning` | reasoning tokens; `reasoning_relation` says how they relate to output |

Derived values:

- `prompt_total = input_uncached + cache_read + cache_write`
- `output_billable = output_total`, plus `reasoning` only when `reasoning_relation` is `separate`
- `processed_total = prompt_total + output_billable`

Unknown values stay `null`. A total over records where some values are unknown is the sum of the
known values, and `unknown_fields` counts the records that lacked each field.

## Claude Code

- One API response is written as several assistant lines (one per content block) that repeat the
  same `message.usage`. Usage is counted once per `message.id` (the response id); lines of one
  response that differ only in whether they carry `requestId` are still merged.
- Fallbacks: `requestId` when `message.id` is missing, then the line `uuid` (with a
  `dedupe_fallback` warning, because a uuid cannot merge the lines of one response).
- Tool calls are counted once per tool-use id across all inputs, so resumed copies of a session do
  not double tool statistics.
- When duplicate lines disagree, the record with the larger token magnitude is kept (streamed
  partial lines) and a `conflicting_duplicate_usage` warning is raised.
- A line whose `uuid` was already seen (in any input) is skipped as a duplicate event line; this
  removes copies made by resumed or forked sessions.
- `input_tokens` excludes cache reads and writes. `cache_creation.ephemeral_5m/1h` is a breakdown of
  `cache_creation_input_tokens`; `output_tokens_details.thinking_tokens` is a detail of
  `output_tokens` (relation `subset_of_output`). Neither is added on top.
- `usage.iterations[]` is never added; its sum is compared with the top-level values and a
  mismatch raises `iterations_mismatch` (semantics unverified).
- Synthetic API error lines (`model: "<synthetic>"`, zero usage) are not usage records; they are
  counted as API errors (and rate-limit rejections when `rate_limit_info.status` is `rejected`).
- Subagent files `<session>/subagents/agent-*.jsonl` are read as part of the session and linked to
  the delegating call through `toolUseResult.agentId`.
- Cross-check: the number of `api-request` lines is reported beside the number of unique requests.

## Codex

- Preferred: `token_usage_record` lines, summed once per unique `response_id`. Duplicate records
  are ignored and reported (`duplicate_usage_record`). Cross-checks: maximum
  `thread_token_usage` per thread, and the final cumulative `token_count` total.
- If the cumulative total exceeds the records by more than 1% (records cover only part of the
  session), totals come from the cumulative counters, the records become a cross-check, a
  `records_incomplete` warning is raised and the report is partial.
- Otherwise: `event_msg.token_count.info.total_token_usage` is cumulative. Consecutive identical
  totals are repeats and are skipped. A decrease of input, or of input plus output, starts a new
  segment (resume or fork); a dip in any other single field is clamped to zero and raises
  `cumulative_field_dip`. Usage is the sum of the deltas. A field missing from either event of a
  delta stays unknown (`null`), never zero. A delta equal to that event's `last_token_usage` is
  marked as a single request. Delta
  records are deduplicated by (timestamp, cumulative values) so a replayed history in another
  input is counted once; for these records the smaller delta wins.
- `last_token_usage` is never summed for totals (it repeats with the cumulative total and does not
  capture all usage); its sum is reported as a cross-check.
- `cached_input_tokens` is a subset of `input_tokens`, so `input_uncached = input - cached`.
  `cache_write_input_tokens`, when present and when it fits inside the non-cached input, is
  treated as part of it (codex-rs computes non-cached input as input minus cached); this relation
  is unverified and a warning is raised when the value does not fit.
- `reasoning_output_tokens` is a subset of `output_tokens`.
- `total_tokens` is the context-window count in codex-rs and is never used for billing.
- Usage increments from cumulative counters are not requests; per-request context sizes are not
  available in that mode. Long-context price tiers are applied only to single requests; an
  increment that combines several requests and exceeds a threshold in total is priced at standard
  rates, with the long-context price reported as `total_usd_high` and a `long_context_unresolved`
  warning.
- Known limit: if a resumed rollout continues a cumulative counter from another file without
  replaying that file's lines, analyzing both files counts the earlier usage twice. Analyze such
  files separately, or compare with the `records_vs_cumulative_total_token_usage` cross-check.

## OpenCode

- One usage record per `session_message` of type `assistant` or `compaction` (compaction
  messages record the usage of the compaction request itself). Child sessions
  (`session_v2.parent_id`) are included as agents.
- `tokens.input` excludes cache reads and writes; `tokens.reasoning` is additional to
  `tokens.output` (relation `separate`), as OpenCode's own `TokenUsage.total` and cost
  calculation treat it.
- `session_v2` token and cost columns are compared with the sums of message values and both are
  reported (`session_v2_aggregate_vs_message_sum`); they are never added.
- `cost` is recorded cost in USD as written by OpenCode (provider-reported where available,
  otherwise OpenCode's catalog price). It is shown separately from TokenLens estimates.
- OpenCode may rescale recorded tokens to the provider-reported context size, so recorded tokens
  can differ slightly from billed tokens.

## Generic JSON or JSONL

A mapping file declares JSON-pointer paths and semantics: incremental or cumulative counters,
cached input as a subset of input or separate, and the reasoning relation. See
`references/adapters.md`.

## Durations

- Wall clock: first to last timestamp on the merged timeline of all agents.
- Active time: sum of gaps between consecutive timestamps that are at most `--idle-gap` seconds
  (default 300). Longer gaps are listed and classified as `tool_call_pending` when a tool call
  was outstanding, otherwise `between_events`. Long gaps with a pending tool call (for example a
  long test run) are reported as `tool_wait_s`, and `active_including_tool_waits_s` adds them
  back.
- Agent active time summed across agents is labelled agent-time, not wall clock.
- Critical path: children of the same parent whose spans overlap form a parallel group; the child
  that ends last is critical and the others have slack. `overlap_saved_s` is the difference
  between the summed spans and the group's wall time.

## Cache measures

- `read_share_of_prompt = cache_read / prompt_total`; `reads_per_written_token = cache_read / cache_write`.
- Likely cache expiry (inferred, heuristic): within one agent, a request that starts more than the
  assumed TTL after the previous request (300 s; 3600 s when 1-hour writes were used; 600 s for
  Codex) and writes or re-sends at least 1,024 tokens while reading less than half of the
  previous prompt from cache.

## Inputs

The same file given twice, or two files with identical content, are read once; the duplicate is
listed in `coverage.skipped` with `duplicate: true` and a `duplicate_input` warning.

## Status

Corrupted lines, oversized lines, skipped or unsupported inputs, budget limits and incomplete
Codex records make the report `partial`. Unknown entry types and duplicate inputs are coverage
notes, not failures.
