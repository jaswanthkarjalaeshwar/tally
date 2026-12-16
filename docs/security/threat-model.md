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
- Secret redaction is best effort, based on key names and value patterns. Structured tool
  inputs are redacted by key name before serialization (password, passwd, passphrase, pwd,
  secret, token, api key, access key, private key, client secret, authorization, cookie,
  credential, account key, shared access key, connection string and similar). Remaining text is
  scanned for known token prefixes (also when glued to other text), assignments in plain, quoted,
  escaped-JSON, `=>` and connection-string form (`AccountKey=`, `SharedAccessKey=`, `Password=`),
  XML elements, secret flags (`--password`, `--client-secret VALUE`, also when the value is the
  next argv element), name/value pairs whose name is secret-like (Kubernetes env style, JSON or
  YAML), `.netrc` lines, `curl -u`, `sshpass -p`,
  mysql `-p`, Basic and Bearer authorization and URL credentials. Report identifiers (model,
  session, agent and tool names) that look secret-like are replaced by a short hash. A secret with
  no recognizable key or shape (for example a bare random string passed positionally) can still
  appear in a `--content-analysis` excerpt, so content mode carries residual risk. The
  metadata-only default, which writes no message or tool text, is the real control.
- An agent may still follow instructions it sees in excerpts; SKILL.md tells it not to.
