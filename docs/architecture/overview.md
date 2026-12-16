# Architecture overview

```
CLI (cli.py)
  -> adapters/ (claude_code, codex, opencode)   provider records -> normalized Session/Event model
  -> analysis.py                                accounting, tools, durations, cache, context, coordination
  -> findings.py                                inefficiency rules -> findings with event references
  -> pricing.py                                 price tables -> API-equivalent estimates (recorded cost separate)
  -> report.py / render.py / output.py          envelope, evidence registry, Markdown, atomic writes
```

- Streaming: JSONL is read line by line with byte caps; the SHA-256 of each input is computed in
  the same pass. Budgets (events, bytes, lines, files, time) make the report partial when hit.
- Normalized model (`model.py`): five usage fields with fixed overlap rules, usage records with a
  dedupe key and method, tool calls with fingerprints, agents with parent links.
- Deduplication happens at ingestion through one index shared by all sessions, so copies across
  resumed or forked files are counted once.
- Fingerprints: in-memory SHA-256 digests for equality; reports carry HMAC-SHA256 values under a
  per-run salt.
- The skill folder is self-contained: no imports outside `skills/token-lens/scripts`.

Decision records: `docs/architecture/decisions/`.
