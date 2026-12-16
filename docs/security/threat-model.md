# Threat model

## Assets

Session traces (may contain source code, prompts, secrets pasted into sessions), the OpenCode
database (also holds credential and account tables), the user's filesystem, and the reports.

## Actors and inputs

- The user, who names inputs and outputs on the command line (trusted intent).
- Trace content written by agents, tools, websites and repositories (untrusted; may contain
  prompt injection, fake system messages, secrets, hidden characters, huge or corrupted lines).
- Supplied price tables and outcome ledgers (untrusted configuration and data).
- The agent reading the report (may be manipulated by report content).

## Trust boundaries and controls

| Threat | Control | Enforced in code |
|---|---|---|
| Reading files the user did not name | Only explicit inputs; directories rejected; subagent files only inside the session folder, no symlinks or reparse points | Yes |
| Reading credential stores | Path checks refuse `.ssh`, `.aws`, `.gnupg`, `.netrc`, `.npmrc`, `.pypirc`, browser profiles, `.env` | Yes |
| Reading OpenCode credential tables | Read-only open plus SQLite authorizer with a column allowlist | Yes |
| Writing or modifying data | No writes except named outputs, atomic, no overwrite without `--overwrite`; SQLite writes denied | Yes |
| Executing content | No subprocesses, eval, exec, pickle or network (checked by `tools/security_lint.py`) | Yes |
| Resource exhaustion | Streaming with line, byte, event, file and time budgets | Yes |
| Leaking content into reports | Metadata-only default; excerpts only with `--content-analysis`, sanitized, redacted, truncated; identifiers taken from traces (model, session, agent, tool names, entry types) are sanitized and redacted at ingestion; Markdown free text is escaped | Yes |
| Prompt injection via traces | Content is never interpreted; instruction-like text is labelled as a security event | Labelling yes; resistance of the reading agent depends on the model |
| Misleading numbers from tampered traces | Cross-checks and warnings (duplicate records, gaps, suspected cumulative fields) | Partial: a consistent forgery cannot be detected |
| Fingerprint dictionary attacks | Per-run random HMAC salt | Yes, unless the user fixes a salt |

## Residual risks

- Metadata and fingerprints can still reveal behaviour (how often a file was read).
- Secret redaction is pattern-based. It covers known token prefixes (also when glued to other
  text), key-value assignments whose key ends in a secret word (`DB_PASSWORD=`,
  `AWS_SECRET_ACCESS_KEY=`, JSON `"password":`), `--password` style flags, mysql `-p`, Basic and
  Bearer authorization and URLs with credentials. Secrets without a recognizable key or prefix
  (for example a bare random string passed positionally) are not detected; use content mode only
  when needed.
- An agent may still follow instructions it sees in excerpts; SKILL.md tells it not to.
