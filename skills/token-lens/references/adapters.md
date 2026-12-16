# Adapters and format facts

Labels: VERIFIED (checked against the provider's source or a metadata-only probe of real
traces), UNVERIFIED (handled defensively). Unknown fields are ignored; unknown entry types are
skipped and counted in `coverage.unknown_types`.

## Claude Code (`claude-code/1`)

- Files: `~/.claude/projects/<encoded-project>/<session>.jsonl`; subagents in
  `<session>/subagents/agent-<agentId>.jsonl` (read automatically unless `--no-subagents`; no
  symlinks, must stay inside the session folder). Other files in the session folder are ignored.
- The project folder name replaces separators, the drive colon, spaces and dots with `-`. It is
  lossy: TokenLens matches it, never decodes it.
- Line types used: `assistant`, `user`, `system` (`compact_boundary`), `attachment`
  (`rereadEntry` hints), `api-request` (counted). Known but ignored: `api-request-route`,
  `api-request-blob`, `api-request-shape`, `data-flow-records`, `last-prompt`, `custom-title`,
  `bridge-session`, `atis-latch`, `agent-name`, `relocated`, `summary`, `file-history-snapshot`.
- VERIFIED: repeated usage across the lines of one response; `input_tokens` excludes cache;
  cache breakdown and thinking tokens are details; error fields (`isApiErrorMessage`,
  `apiErrorStatus`, `apiErrorParams.rate_limit_info`); delegation tool `Agent` (older `Task`)
  linked via `toolUseResult.agentId`.
- UNVERIFIED: `usage.iterations[]` relation to the top level; `compact_boundary` (documented in
  older versions, not observed recently); `rereadEntry` semantics; `system` error subtypes.
- Tool kinds: Read (read), Glob/Grep (search), Write/Edit/MultiEdit/NotebookEdit (write),
  Bash/PowerShell (shell, state change unknown), WebFetch/WebSearch (web), Agent/Task (delegate),
  `mcp__*` (mcp).

## Codex (`codex/1`)

- Files: `~/.codex/sessions/YYYY/MM/DD/rollout-<timestamp>-<uuid>.jsonl`. No official format
  documentation exists; codex-rs `protocol.rs` is the primary source.
- VERIFIED: line envelope `{timestamp, type, payload}`; `token_usage_record` is "best-effort
  Responses API usage observed for one completed response"; cumulative `total_token_usage` with
  repeated identical events; cached input subset of input; reasoning subset of output;
  `total_tokens` is the context-window count.
- UNVERIFIED: `cache_write_input_tokens` relation to input (inferred subset); `thread_id` and
  `root_turn_id` sub-thread semantics (non-session threads become agents labelled
  `thread:<id>`); `archived_sessions`.
- Tools: `shell`/`exec`/`js` and similar are shell calls; simple single-file read commands
  (`cat`, `sed -n 'a,bp'`, `head`, `tail`, `Get-Content`) are recognized as reads; `apply_patch`
  is a write whose targets come from the patch headers. Errors come from `exit_code` metadata,
  `Exit code: N` text or `exec_command_end`.

## OpenCode (`opencode/1`)

- Database: `~/.local/share/opencode/opencode.db` (same relative path under `%USERPROFILE%` on
  Windows; `opencode debug paths db` prints it; `OPENCODE_DB` can move it). Pass `--session ID`.
- Access: opened with `mode=ro` (falls back to `immutable=1` with a warning). An SQLite
  authorizer allows reads of `session_v2`, `session_message` and `session_part` columns on an
  explicit list only; every other table (including `credential`, `account`, `control_account`)
  and every write is denied by SQLite itself.
- VERIFIED (OpenCode source, `packages/core/src/session/usage.ts`,
  `packages/schema/src/session-message.ts`, `packages/schema/src/token-usage.ts`): one assistant
  message per model step with `tokens {input, output, reasoning, cache {read, write}}`, `cost`
  (USD), `retry`, `error`, `content[]` tool parts; reasoning additional to output; compaction
  messages carry their own usage; `idle` messages end a turn with an outcome.
- UNVERIFIED: the `opencode export` JSON shape (undocumented upstream; parsed defensively, both
  v2 message objects and v1 `{info, parts}` objects); delegation links through
  `state.metadata.sessionId`.

## Generic JSON or JSONL

Supply `--provider generic --mapping mapping.json`. See the mapping format in the repository
fixtures (`fixtures/generic/mapping.json`) and `references/output-contract.md`.
