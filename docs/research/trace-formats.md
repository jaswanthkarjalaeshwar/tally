# Trace formats: verified facts

These facts were verified on 2026-12-15 with metadata-only probes of real local session stores:
key names, value types and counts only, no content. No message text, file paths or tool
arguments were read or recorded. Fixtures in this repository are synthetic and were built from
these facts. Items marked UNVERIFIED are handled defensively by the adapters.

## Claude Code (CLI 2.1.335 and 2.1.347)

Layout

- Main transcript: `~/.claude/projects/<encoded-project-path>/<sessionId>.jsonl`. The encoded
  folder name replaces path separators, the drive colon, spaces and dots with `-` (example shape:
  `C--Users-name-Some-Folder---Sub`). The encoding is lossy: match on it, never decode it.
- Subagent transcripts: `~/.claude/projects/<project>/<sessionId>/subagents/agent-<agentId>.jsonl`.
  Lines have `isSidechain: true`, an `agentId` and the parent's `sessionId`.
- Other entries under `<project>/<sessionId>/` (for example `tool-results/` with persisted large
  tool outputs) are unrelated to accounting and are ignored.

Line types (field `type`): assistant, user, system, attachment, api-request, api-request-route,
api-request-blob, api-request-shape, data-flow-records, last-prompt, custom-title, bridge-session,
atis-latch, agent-name, relocated. Older versions also wrote `summary` and
`file-history-snapshot`. Unknown types are skipped and counted, never treated as errors.

Common fields: `uuid`, `parentUuid`, `sessionId`, `timestamp` (ISO 8601 UTC), `cwd`, `gitBranch`,
`version`, `entrypoint`, `isSidechain`, `userType`, `type`. Assistant lines add `requestId` and
`message {id, model, role, type, stop_reason, stop_sequence, content[], usage}`; some add
`thinkingDurationMs`, `toolInputStreamMs`, `effort`, `requestedModel`.

Content blocks (`message.content[].type`): text, thinking, tool_use `{id, name, input, caller}` on
assistant lines, tool_result `{tool_use_id, is_error, content}` on user lines, tool_addition.

`message.usage`: `input_tokens`, `output_tokens`, `cache_creation_input_tokens`,
`cache_read_input_tokens`, `cache_creation {ephemeral_5m_input_tokens, ephemeral_1h_input_tokens}`
(a breakdown of `cache_creation_input_tokens`, never added to it), `output_tokens_details
{thinking_tokens}` (a detail of output, never added to it), `server_tool_use {web_search_requests,
web_fetch_requests}`, `service_tier`, `speed`, `inference_geo`, `fallback_credit`, and
`iterations[]` (per-iteration objects with the same token fields; not added to the top level;
UNVERIFIED whether the top level always equals their sum, so it is cross-checked).

Key accounting fact: one API response is written as several assistant lines (one per content
block), and every line of the same response carries identical usage. In the probed stores, main
transcripts had 1113 assistant lines for 475 unique requests (348 multi-line groups, all with
identical usage, up to 5 lines per group); subagent transcripts had 51 lines for 14 requests.
Summing lines overcounts by 2.3 to 3.6 times. The number of `api-request` lines matched the
number of unique requests in both samples (semantics otherwise UNVERIFIED).

Semantics (Anthropic API): `input_tokens` excludes cache reads and cache writes.

Errors and limits: `isApiErrorMessage: true`, `apiError`, `apiErrorStatus`, `apiErrorType`,
`apiErrorParams.rate_limit_info {status, rateLimitType, resetsAt, ...}`. Tool failures:
`tool_result.is_error: true`.

Delegation: the delegation tool is `Agent` (older versions: `Task`). The parent's tool_result line
carries `toolUseResult.agentId` (also `resumedAgentId`, `revivedAgentId`) linking to
`subagents/agent-<agentId>.jsonl`. Subagents may use a different model than the parent.

Re-reads: `attachment.rereadEntry {contentHash, contentLength, timestamp}` appears when the harness
detects a file re-read (semantics UNVERIFIED).

Compaction: documented in older versions as `type: "system"`, `subtype: "compact_boundary"` with
`compactMetadata {trigger, preTokens}`; not present in the probed files, so it is supported
defensively. `costUSD` existed in older versions and was absent.

## Codex (desktop and CLI rollouts)

Layout: `~/.codex/sessions/YYYY/MM/DD/rollout-<timestamp>-<uuid>.jsonl`.

Each line is `{timestamp, type, payload}`; `token_usage_record` lines also have `ordinal`.

- `session_meta {id, timestamp, cwd, originator, cli_version, source, ...}`
- `turn_context {turn_id, model, effort, cwd, approval_policy, sandbox_policy, summary}`
- `response_item` with payload types `message`, `reasoning`, `function_call {name, call_id,
  arguments}`, `function_call_output {call_id, output}`, `custom_tool_call {name, call_id, status,
  input}`, `custom_tool_call_output {call_id}`, `additional_tools`
- `event_msg` with payload types `token_count`, `task_started {turn_id}`, `task_complete {turn_id,
  last_agent_message}`, `item_completed`, `thread_settings_applied` (older versions emit more)
- `token_usage_record {response_id, session_id, thread_id, root_turn_id, turn_id, model (only
  sometimes), usage, turn_token_usage, thread_token_usage}`
- `compacted {message, window_id, window_number, ..., latest_token_usage_record, ...}`
- `world_state {full, state}`

`token_count` payload: `info {total_token_usage, last_token_usage, model_context_window,
last_usage_includes_reasoning}` and `rate_limits {primary, secondary, ...}`. Usage keys:
`input_tokens`, `cached_input_tokens`, `cache_write_input_tokens`, `output_tokens`,
`reasoning_output_tokens`, `total_tokens`.

Verified on 10266 usage objects: `cached_input_tokens <= input_tokens` always (cached input is a
subset of input); `reasoning_output_tokens <= output_tokens` always (subset);
`total_tokens == input_tokens + output_tokens` in 10222 of 10266 objects, so it is computed from
components and never trusted for billing.

Key accounting facts: `total_token_usage` is cumulative and never decreased in the sample; 77
consecutive `token_count` events repeated identical totals, so summing `last_token_usage` double
counts repeats; even without repeats the sum of `last_token_usage` fell short of the final
cumulative total. Preferred accounting: per unique `response_id` when `token_usage_record` lines
exist (cross-checked against `thread_token_usage` and the cumulative total), otherwise the
cumulative total with new segments on decreases.

Tools seen: `function_call` "js" and `custom_tool_call` "exec". `thread_id` and `root_turn_id`
suggest sub-threads (semantics UNVERIFIED).

## OpenCode (SQLite storage)

Layout: `~/.local/share/opencode/opencode.db` in WAL mode (the same relative path under
`%USERPROFILE%` on Windows).

Access rules: open read-only; if locking prevents that, `immutable=1` with a warning. Query only
the needed tables and columns: the database also holds `account`, `credential` and
`control_account` tables with tokens, which must never be read.

Tables used: `session_v2` (id, parent_id, fork_session_id, version, agent, model, cost, token
columns, time columns, ...), `session_message` (id, session_id, type, seq, time_created,
time_updated, data JSON; types assistant, compaction, idle, synthetic, system, user) and
`session_part` (empty in the probed store; parts were embedded in `session_message.data`).

Assistant `data`: `agent`, `model {id, providerID, variant}`, `finish`, `error`, `time {created,
completed, streamed}` (epoch milliseconds), `cost`, `tokens {input, output, reasoning, cache {read,
write}}`, `content[]` with types tool, reasoning and text. Compaction messages carry their own
model, cost and tokens.

Semantics: `tokens.input` excludes cache reads. The `session_v2` token columns slightly exceeded
the sum of per-message tokens in the probed store, so both are reported with the gap. Whether
`tokens.output` includes reasoning was settled by reading the OpenCode source (see
`skills/token-lens/references/adapters.md`): reasoning is additional to output.
