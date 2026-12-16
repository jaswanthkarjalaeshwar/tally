# TokenLens

TokenLens is an Agent Skill and a standalone command-line tool that explains where Claude Code,
Codex and OpenCode sessions spend tokens, time and money. It reads local session traces, computes
deduplicated totals, finds inefficiency patterns (duplicate reads, repeated failing calls,
oversized tool output, loops, cache expiry after idle gaps) and links every finding to the trace
events that support it.

Status: version 0.1.0, unreleased and experimental. The deterministic core is tested and has been
through an independent review (no open critical or high findings). It has been run live in Codex
and OpenCode; Claude Code has not been runtime-tested yet (see `COMPATIBILITY.md`).

## Why install it instead of asking your agent

An agent asked "where did my tokens go?" reads a few log lines and estimates. TokenLens computes:

- Correct totals. Claude Code writes one API response as several log lines with identical usage;
  summing lines overcounts by 2 to 4 times. Codex logs cumulative counters that repeat and reset.
  OpenCode reports reasoning tokens in addition to output. TokenLens handles each of these, says
  which method it used and reports cross-check gaps instead of hiding them
  (`skills/token-lens/references/accounting.md`).
- Evidence. Each finding cites trace locations (`in-1:L42`) that you can open and check.
- Privacy by default. Reports contain counts, sizes and salted fingerprints, not message text.
- Reproducibility. `--deterministic` output is byte-identical across runs; the JSON report
  follows a versioned schema.

## Install

The skill is the folder `skills/token-lens`. It needs Python 3.10 or newer and nothing else.

| Agent | Project scope | User scope |
|---|---|---|
| Claude Code | `.claude/skills/token-lens/` | `~/.claude/skills/token-lens/` |
| Codex | `.agents/skills/token-lens/` | `~/.agents/skills/token-lens/` |
| OpenCode | `.opencode/skills/`, `.claude/skills/` or `.agents/skills/` | `~/.config/opencode/skills/`, `~/.claude/skills/` or `~/.agents/skills/` |

On Windows the user paths are under `%USERPROFILE%`. Claude Code and Codex do not read each
other's folders, so using both needs two copies.

- Installer script (prints a plan, copies only with `--yes`, never edits agent settings):
  `python tools/install_skill.py --agent all --scope user --yes`
- Manual: copy `skills/token-lens` into one of the folders above.
- `npx skills add <owner>/<repo>@<commit> --skill token-lens` (vercel-labs skills CLI).
- Claude Code plugin: `claude plugin marketplace add <owner>/<repo>@<commit>`, then
  `claude plugin install token-lens@token-lens`.

Replace `<owner>/<repo>` with the repository location; pin a commit.

## Use it

Ask your agent, for example:

- "Why did this Claude Code session use so many tokens?"
- "Analyze the cost of my last Codex session."
- "Where are my subagents duplicating work?"

Explicit invocation: Claude Code `/token-lens`, Codex `$token-lens`, OpenCode `@token-lens`.
Codex 0.176 and later hides skill descriptions by default; set `omit_skill_descriptions = false`
or invoke the skill explicitly.

Direct CLI (use `python3`, `python` or `py -3`):

```
python3 -I skills/token-lens/scripts/token_lens.py analyze ~/.claude/projects/<project>/<session>.jsonl
python3 -I skills/token-lens/scripts/token_lens.py analyze rollout-....jsonl --format json --json-out report.json
python3 -I skills/token-lens/scripts/token_lens.py analyze ~/.local/share/opencode/opencode.db --session ses_...
python3 -I skills/token-lens/scripts/token_lens.py discover --provider claude-code --project-dir .
python3 -I skills/token-lens/scripts/token_lens.py compare session-a.jsonl session-b.jsonl
python3 -I skills/token-lens/scripts/token_lens.py simulate session.jsonl
python3 -I skills/token-lens/scripts/token_lens.py forecast s1.jsonl s2.jsonl s3.jsonl --sessions 20
python3 -I skills/token-lens/scripts/token_lens.py analyze events.jsonl --provider generic --mapping mapping.json
python3 -I skills/token-lens/scripts/token_lens.py pricing show
```

Excerpt from a run on the synthetic fixture `fixtures/claude-code/basic` (deterministic mode;
lines copied verbatim, other lines omitted):

```
| Category | Tokens |
|---|---:|
| Input, uncached | 525 |
| Cache read | 28,800 |
| Cache write | 14,250 |
| Output | 880 |
| Reasoning (included in output) | 20 (10 records unknown) |
| Total processed | 44,455 |

Usage records counted: 11 (after deduplication).
API-equivalent estimate: **$0.0652**
Wall clock 21.0 min, active 4.2 min (gaps over 5.0 min excluded: 2 gaps, 16.8 min, of which 0.0 s waiting on a pending tool call).
- [F-d578cb8a7c96] **low** duplicate_read: File read 1 more time(s) without an intervening write (confidence high; evidence E-ea23a8532323, E-e1507353d2b9)
- [F-c7880afea782] **low** repeated_tool_failure: Identical Bash call failed 2 times (confidence high; evidence E-1f390f8af7aa, E-369c8979bad7)
```

## Permissions

TokenLens reads only the files you name (plus Claude Code subagent files inside that session's
folder) and writes only the output files you name. It makes no network connections and starts no
processes.

## Security and privacy

- Trace content is treated as untrusted data. Instruction-like text is labelled, never acted on.
- Metadata-only by default; `--content-analysis` adds sanitized, redacted excerpts of at most 240
  characters.
- Credential stores and `.env` files are refused. OpenCode databases are opened read-only with an
  SQLite authorizer that only allows an explicit table and column list.
- Details: `skills/token-lens/references/security-privacy.md`, `docs/security/threat-model.md`,
  `SECURITY.md`.

## Limitations

- Only what the trace records is visible. Tool output sizes are characters, so token figures
  derived from them are approximate.
- Cost figures are API-equivalent estimates from bundled price tables verified on 2026-12-16;
  subscriptions are not billed this way, and unknown models stay unpriced.
- No forecasting of rate limits, resets or subscription quotas.
- Formats change without notice. Unknown entries are skipped and counted; unverified semantics are
  listed in `skills/token-lens/references/adapters.md`.

## Compatibility

Direct CLI on Windows 11 with Python 3.13 and 3.14 is tested by the suite. Live runs in Codex
0.178 and OpenCode 2.2.7 activated the skill from a plain question and reproduced the expected
totals ([runtime tests](docs/evaluation/runtime-tests.md)). Claude Code is documented but untested
as a skill host. See `COMPATIBILITY.md`.

## Uninstall

Delete the `token-lens` folder from the skill directories listed above. TokenLens keeps no other
state.

## License

MIT. See `LICENSE`.
