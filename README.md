# TokenLens

See where your coding agent spends tokens and time and money. Then cut the waste.

## What it does

Coding agents like Claude Code or Codex or OpenCode keep a log of every session. TokenLens reads that log on your own machine and tells you in plain English:

* how many tokens the session really used
* what that would cost at public API prices
* where the time went
* which habits wasted tokens and exactly where they happened

Every finding points to the exact lines in the log that back it up. You can check it yourself instead of trusting a guess.

It works as a skill inside your agent and as a normal command line tool. It runs offline and needs nothing but Python.

## Why I built it

Agent bills are hard to read. You see one big number at the end and no idea which step cost what.

The logs do not help much if you just add them up. Claude Code writes one API response as several log lines that repeat the same usage. Codex keeps running totals that repeat. On real session logs a simple sum counted the same tokens 2 to 4 times over. I wanted numbers I can trust.

I also believe you cannot fix waste you cannot see. Reading the same file again and again or retrying a command that keeps failing or dumping a huge output into the context all cost real money. Those patterns are easy to fix once something points at them.

And session logs hold your code and sometimes your secrets. A tool that reads them should stay on your machine and print as little of that content as possible. TokenLens does exactly that.

## Who it is for

* People who use coding agents every day and want to know where the tokens go
* Teams who want to compare sessions or estimate what a workload will cost
* Anyone who builds agent workflows and wants hard numbers instead of hunches

## What you get

A short report on screen and a full JSON report when you want one. This excerpt comes from a real run on the synthetic sample session in `fixtures/claude-code/basic`:

```text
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

* Tokens are split into uncached input and cache reads and cache writes and output.
* Cost is an estimate at public API list prices and the report says so.
* Time shows wall clock and active time. Parallel subagents never get counted twice.
* Each finding has an id plus evidence ids that resolve to exact log lines.
* Recommendations are advice only. TokenLens never changes anything.

## Install

TokenLens is one folder: `skills/token-lens`. It needs Python 3.10 or newer and nothing else.

| Agent | For one project | For all your projects |
|---|---|---|
| Claude Code | `.claude/skills/token-lens/` | `~/.claude/skills/token-lens/` |
| Codex | `.agents/skills/token-lens/` | `~/.agents/skills/token-lens/` |
| OpenCode | `.opencode/skills/token-lens/` | `~/.config/opencode/skills/token-lens/` |

OpenCode also reads the Claude Code and Codex folders. On Windows `~` is your user folder.

Pick one way:

* Copy `skills/token-lens` into a folder from the table.
* Run the installer from a clone of this repository. It prints a plan first and copies only when you add `--yes`. It never edits your agent settings.
* Use the skills CLI: `npx skills add jaswanthkarjalaeshwar/token-lens --skill token-lens`
* Use the Claude Code plugin route: `claude plugin marketplace add jaswanthkarjalaeshwar/token-lens` and then `claude plugin install token-lens@token-lens`

```
python tools/install_skill.py --agent claude-code --scope user --yes
python tools/install_skill.py --agent all --scope project --project-dir . --yes
```

`--agent all` installs one copy for Claude Code and one for Codex. OpenCode picks up either.

## Use it

Just ask your agent:

* "Why is this session using so many tokens?"
* "What did my last Codex session cost?"
* "Where are my subagents doing the same work twice?"
* "Why is my coding agent so slow?"

Or call the skill by name: `/token-lens` in Claude Code or `$token-lens` in Codex or `@token-lens` in OpenCode. Newer Codex versions hide skill descriptions by default. If Codex does not pick the skill on its own just name it with `$token-lens`.

You can also run it yourself. Use `python3` or `python` or `py -3` depending on your system:

```
python3 -I skills/token-lens/scripts/token_lens.py analyze ~/.claude/projects/<project>/<session>.jsonl
python3 -I skills/token-lens/scripts/token_lens.py analyze rollout-....jsonl --format json --json-out report.json
python3 -I skills/token-lens/scripts/token_lens.py analyze ~/.local/share/opencode/opencode.db --session <id>
python3 -I skills/token-lens/scripts/token_lens.py discover --provider claude-code --project-dir .
python3 -I skills/token-lens/scripts/token_lens.py compare session-a.jsonl session-b.jsonl
python3 -I skills/token-lens/scripts/token_lens.py simulate session.jsonl
python3 -I skills/token-lens/scripts/token_lens.py forecast s1.jsonl s2.jsonl s3.jsonl --sessions 20
python3 -I skills/token-lens/scripts/token_lens.py pricing show
```

| Command | What it does |
|---|---|
| `analyze` | Full report for one or more session logs |
| `compare` | Puts sessions side by side. It never calls one better unless you say the tasks were comparable |
| `simulate` | Estimates savings ranges under stated assumptions. Estimates and not promises |
| `forecast` | Projects tokens and cost for future sessions from past ones with sample size and spread |
| `discover` | Lists session files for one project without reading them |
| `detect` | Tells you which format a file is |
| `pricing` | Shows or checks the price tables |
| `capabilities` | Shows what the tool can do on this machine |

Handy options: `--session` picks an OpenCode session. `--outcomes ledger.json` gives tokens per verified result. `--content-analysis` adds short cleaned excerpts. `--deterministic` gives identical output on every run. `--fail-on medium` fails a CI step when findings reach that severity.

Markdown goes to the screen by default. `--format json` prints the full report. `--json-out` and `--md-out` write files and never overwrite one unless you add `--overwrite`. The JSON follows a versioned schema in `skills/token-lens/assets/schemas/report.schema.json` and every field is explained in `skills/token-lens/references/output-contract.md`.

Exit codes: 0 means a report was produced. 1 means a gate you asked for failed. 2 means a usage error. 3 means something was refused for safety. 4 means the input was unusable.

## What it can read

* Claude Code session logs plus their subagent logs
* Codex rollout logs
* The OpenCode database (opened read only)
* `opencode export` files (experimental)
* Any JSON or JSONL log once you describe its fields in a small mapping file
* OpenTelemetry GenAI spans (experimental)

## What it looks for

* The same file read again with no change in between
* The same search or command repeated for no reason
* A call that keeps failing with the same input
* Tool outputs so big they weigh down every later request
* Whole file reads of large files
* Loops where the agent repeats the same steps and gets the same result
* The same task handed to subagents more than once and oversized handoffs
* Prompt cache that likely expired during a long pause
* API errors and rate limit rejections

## How the numbers are counted

Every agent logs usage its own way so TokenLens has rules per agent:

* Claude Code: once per API response no matter how many log lines repeat it
* Codex: once per response record or from the running total when records are missing
* OpenCode: once per message with reasoning tokens counted on top of output just like OpenCode does

Unknown values stay unknown. They never turn into zero. When two independent totals disagree the report shows both and the gap. The full method is in `skills/token-lens/references/accounting.md`.

## About cost

Cost is an estimate at public API list prices. If you pay through a subscription your real bill works differently. Prices come from the official Anthropic and OpenAI pricing pages as checked on 16 December 2026. A model without a verified price stays unpriced instead of getting a guess. When the agent recorded its own cost (OpenCode does) the report shows it next to the estimate and never mixes the two.

## Privacy and safety

* Everything runs on your machine. No network. No telemetry. No uploads.
* It reads only the files you name. It refuses credential folders such as `.ssh` and `.aws` and it never reads `.env` files.
* By default the report holds counts and sizes and salted fingerprints. No message text. No file contents. No file paths.
* `--content-analysis` adds short cleaned excerpts with secrets masked. Masking is best effort so only turn it on when you need it.
* Text inside a log is treated as data. If a log contains instructions TokenLens flags them and does nothing with them.
* The OpenCode database is opened read only and SQLite itself blocks reads outside the session tables.

## Limits

* It only sees what the log recorded. Work the provider does behind the scenes is invisible.
* Token counts for tool output are estimates based on characters.
* Log formats change without notice. Unknown entries are skipped and counted and the report says so.
* It does not forecast rate limits or plan quotas.
* A few format details are not confirmed yet and are handled defensively. They are listed in `skills/token-lens/references/adapters.md`.

## Tested on

* Windows 11 with Python 3.13 and 3.14: the full suite of 100 tests passes.
* Codex CLI 0.178 and OpenCode 2.2.7: live runs on 16 December 2026 passed. In both runs the agent picked the skill on its own and reported totals and cost that matched the expected values. Details are in `docs/evaluation/runtime-tests.md`.
* Claude Code: not tested live yet.
* Linux and macOS and Windows in CI: the GitHub Actions workflow passes on Ubuntu with Python 3.10 and 3.12 and 3.14 and on macOS and Windows with Python 3.13.

## Status

Early release: version 0.1.0. The core is covered by tests and an independent review found no open critical or high issues. Expect rough edges and tell me about them. The review is in `docs/review/`.

## For developers

* Skill folder: `skills/token-lens` with `SKILL.md` and the entry script `scripts/token_lens.py`
* Tests: `python -m unittest discover -s tests -t .`
* Repository checks: `python tools/validate_skill.py` plus the other scripts in `tools/`
* Design notes: `docs/architecture/` and the threat model in `docs/security/threat-model.md`

## Contributing

Issues and pull requests are welcome. Read `CONTRIBUTING.md` first. Please never attach real session logs because they can contain code and secrets. Report security problems privately as described in `SECURITY.md`.

## License

MIT. See `LICENSE`.
