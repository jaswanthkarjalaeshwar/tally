# Security and privacy

## Enforced in code

- Inputs are only the paths named on the command line, deduplicated by canonical path and
  content hash. A named input that is a symbolic link is followed (it was named explicitly); the
  credential-store check is applied to both the given and the resolved path. Directories are
  rejected. Credential
  stores (`.ssh`, `.aws`, `.gnupg`, `.netrc`, `.npmrc`, `.pypirc`, browser profiles, keychains)
  and `.env` files (except `.env.example`, `.env.sample`, `.env.template`) are refused with exit
  code 3 and a `boundary_refused` security event.
- Linked Claude Code subagent files are read only from `<session>/subagents/`, without following
  symbolic links or reparse points, and only if they resolve inside the session folder.
- OpenCode databases are opened read-only; an SQLite authorizer permits reads of an explicit
  table and column allowlist and denies everything else, including writes. It guards the fixed
  queries TokenLens issues; it is not a general SQL sandbox (SQLite does not report columns used
  only in `JOIN ... USING`).
- Streaming with byte, line, event, file and time budgets; hitting one makes the report partial.
- No network access, no subprocesses, no `eval` or `exec`, no pickle.
- Outputs are written only to `--json-out` and `--md-out`, atomically, never over an existing file
  without `--overwrite`, and never into credential locations.

## Privacy modes

- Default (metadata only): reports contain counts, sizes, timestamps, tool names, model ids and
  HMAC fingerprints. No message text, tool input or tool output, and no file paths.
- `--show-paths`: adds sanitized, truncated tool target paths.
- Identifiers read from traces (model, session, agent and tool names, entry types) are sanitized
  and redacted in every mode.
- Redaction is best effort (key names plus value patterns; shapes listed in
  `docs/security/threat-model.md` of the repository). Tool inputs are redacted by key name before
  they are serialized; identifiers that look secret-like are printed as a short hash. Content
  mode therefore carries residual risk: a secret with no recognizable key or shape can appear in an
  excerpt. The metadata-only default is the real control.
- `--content-analysis`: adds sanitized, redacted excerpts of at most 240 characters, enables
  near-duplicate delegation detection and flags instruction-like content as
  `untrusted_instruction_observed` (action `ignored`).
- Fingerprints are HMAC-SHA256 with a random per-run salt (`--fingerprint-salt` for comparable
  runs; `--deterministic` derives the salt from the input bytes). Hashes and metadata can still
  reveal information, such as how often a file was read.

## Model-dependent behaviour

Instruction detection is a heuristic label, not a filter. The real control is structural: the
script cannot act on trace content. Whether an agent follows instructions it sees in a report
depends on the agent; SKILL.md tells it not to.
