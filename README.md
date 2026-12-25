# tally

See where your AI coding agent spends tokens and time and money. Then cut the waste.

## What it is

AI coding agents like Claude Code and Codex and OpenCode write code for you. Everything they read and everything they write is counted in tokens. A token is a small piece of text. Most words are one or two tokens. Tokens are what you pay for.

At the end of a session you see one big number. Nobody tells you what it was spent on.

tally gives you the receipt with every item on it. Your agent already keeps a log of each session on your computer. tally reads that log and tells you:

* how many tokens the session really used
* what that is worth at public prices
* how long the agent worked and how long it sat idle
* which steps were wasted and exactly where they happened

It only reads. It never changes your code or your settings.

```mermaid
flowchart LR
    A["You work with your AI agent"] --> B["It keeps a log on your computer"]
    B --> C["tally reads the log"]
    C --> D["You see where tokens and time and money went"]
```

Some words here may be new to you. They are explained under [Words used here](#words-used-here). If you are here for the commands and the details then jump to [For technical readers](#for-technical-readers).

## Example

You ask your agent "Why did this session cost so much?" and tally looks it up. This is real output for the small sample session in `fixtures/claude-code/basic`. I left out some lines and cut the long ones.

```text
| Cache read | 28,800 |
| Total processed | 44,455 |

API-equivalent estimate: **$0.0652**
Wall clock 21.0 min, active 4.2 min ...

- [F-018c931f5f65] **low** duplicate_read: File read 1 more time(s) ...
- [F-4fa9164a6fd5] **low** repeated_tool_failure: Identical Bash call failed 2 times ...
- [F-45f5e596ed0b] **low** cache_expiry: Prompt cache likely expired ...
```

In plain words:

| The report says | That means |
|---|---|
| `Total processed 44,455` | The agent went through about 44 thousand tokens |
| `Cache read 28,800` | Most of that was text it had already seen. That part is much cheaper |
| `$0.0652` | All of it together is worth about 7 cents at public prices |
| `Wall clock 21.0 min` and `active 4.2 min` | 21 minutes passed but the agent worked for only 4 of them |
| `duplicate_read` | It opened a file again although nothing in it had changed |
| `repeated_tool_failure` | It ran the same failing command twice |
| `cache_expiry` | There was a long break. After it the agent had to load old text again and pay for it again |

Every finding also names its proof. That is the exact line in the log. So you can check it yourself and never have to take my word for it.

## Why I built it

Agent bills are hard to read. You see one number at the end and have no idea which step cost what.

Adding up the log yourself does not help either because agents write the same usage down more than once. On real session logs a simple sum counted the same tokens 2 to 4 times. I wanted numbers I can trust.

I also believe you cannot fix waste you cannot see. Reading the same file again and again costs real money. So does running a command that keeps failing. Both are easy to fix once something points at them.

## When to use it

* A session cost more than you expected and you want to know why
* Your agent feels slow and you want to know what it was doing all that time
* You want to put two sessions side by side
* You want a rough idea of what the next 20 sessions will cost
* Several agents work for you at once and you want to see if they did the same work twice

## When not to use it

* **To check your real bill.** tally uses public list prices. A subscription or a discount changes what you really pay.
* **To find out when your plan limit resets.** It does not know that.
* **To judge the work.** tally counts what a session used. It cannot tell you if the code is any good.
* **To count the tokens in one piece of text.** It reads whole sessions.
* **On logs that are not yours.** Logs can hold private code and even passwords.

## Get started

You need one of the three agents and Python 3.10 or newer. Nothing else.

To check your Python type `python --version` in a terminal. The terminal is the window where you type commands. On Windows open PowerShell. On a Mac open Terminal. If you have no Python yet you can get it for free at [python.org](https://www.python.org/downloads/).

**Claude Code.** Type these two lines in a terminal:

```
claude plugin marketplace add jaswanthkarjalaeshwar/tally
claude plugin install tally@tally
```

If your terminal does not know the word `claude` then use the download below with `--agent claude-code`. That works for the desktop app too.

**Codex or OpenCode.** Click the green Code button at the top of this page and choose Download ZIP. Unpack the file and open a terminal in the folder where `README.md` is. Then type the line for your agent:

```
python tools/install_skill.py --agent codex --scope user --yes
python tools/install_skill.py --agent opencode --scope user --yes
```

On a Mac or on Linux type `python3` instead of `python`.

Now start a new session and just ask in your own words:

* "Why did my last session use so many tokens?"
* "What did this session cost?"
* "Why is my coding agent so slow?"
* "Where did my agents do the same work twice?"

Your agent runs tally and explains the report to you. If it does not think of tally by itself then call it by name. In Claude Code type `/tally` and pick it from the list. In Codex type `$tally`. In OpenCode type `@tally`.

## Is it safe?

* It only reads. The only thing it writes is its own report.
* It works offline. There is no tracking and nothing is uploaded.
* It opens only the log you name. It refuses folders where passwords and keys are kept.
* The report holds numbers and not your text. It shows no messages and no file contents and no names of your project files.
* A log can contain text that tries to give an AI orders. tally points it out and does nothing with it.

One thing to know. When your agent runs tally it also reads the report. So the report goes to your AI provider like everything else in that chat. If you do not want that then run tally yourself with the commands below.

## What it cannot do

* It sees only what the log recorded. Work that happens on the side of the AI provider stays invisible.
* The size of a tool result is counted in characters. The token number for it is an estimate.
* Log formats change without notice. tally skips what it does not know and tells you how much that was.
* It does not guess prices. A model without a verified price stays without a price.

## For technical readers

tally is also a normal command line tool. It is plain Python with no dependencies. Run it from a copy of this repository:

```
python3 -I skills/tally/scripts/tally.py discover --provider claude-code --project-dir ../my-project
python3 -I skills/tally/scripts/tally.py analyze ~/.claude/projects/<project>/<session>.jsonl
python3 -I skills/tally/scripts/tally.py analyze ~/.local/share/opencode/opencode.db --session <id>
python3 -I skills/tally/scripts/tally.py analyze session.jsonl --format json --json-out report.json
python3 -I skills/tally/scripts/tally.py compare session-a.jsonl session-b.jsonl
python3 -I skills/tally/scripts/tally.py simulate session.jsonl
python3 -I skills/tally/scripts/tally.py forecast s1.jsonl s2.jsonl s3.jsonl --sessions 20
```

On Windows use `python` or `py -3`.

| Command | What it does |
|---|---|
| `analyze` | Full report for one or more session logs |
| `compare` | Puts sessions side by side. It never calls one better |
| `simulate` | Estimates how much a change of habits could save. The assumptions are listed |
| `forecast` | Projects tokens and cost for future sessions from past ones |
| `discover` | Lists the session files of one project without reading them |
| `detect` | Tells you which format a file is |
| `pricing` | Shows or checks the price tables |
| `capabilities` | Shows what the tool can do on this machine |

<details>
<summary>Options and output and exit codes</summary>

* `--session` picks an OpenCode session
* `--outcomes ledger.json` gives tokens per verified result
* `--content-analysis` adds short excerpts with secrets masked. Masking is best effort so turn it on only when you need it
* `--deterministic` gives identical output on every run
* `--fail-on medium` fails a CI step when a finding reaches that severity
* `--format json` prints the full report. `--json-out` and `--md-out` write files and never overwrite one unless you add `--overwrite`

The JSON follows a versioned schema in `skills/tally/assets/schemas/report.schema.json`. Every field is explained in `skills/tally/references/output-contract.md`.

| Exit code | Meaning |
|---|---|
| 0 | A report was produced |
| 1 | A gate you asked for failed |
| 2 | Usage error |
| 3 | Refused for safety |
| 4 | The input was unusable |

</details>

<details>
<summary>What it reads and what it looks for</summary>

It reads:

* Claude Code session logs plus the logs of their subagents
* Codex rollout logs
* The OpenCode database. It is opened read only and SQLite itself blocks reads outside the session tables
* `opencode export` files (experimental)
* Any JSON or JSONL log once you describe its fields in a small mapping file
* OpenTelemetry GenAI spans (experimental)

It looks for:

* The same file read again with no change in between
* The same search or command repeated for no reason
* A call that keeps failing with the same input
* Tool results so big that they weigh down every later request
* Large files that were read in full
* Loops where the agent repeats the same steps and gets the same result
* The same task handed to subagents more than once
* A prompt cache that likely expired during a long pause
* API errors and rate limit rejections

</details>

<details>
<summary>How the numbers are counted</summary>

Every agent logs usage in its own way. So tally has rules for each one:

* Claude Code: once per API response no matter how many log lines repeat it
* Codex: once per response record or from the running total when records are missing
* OpenCode: once per message. Reasoning tokens come on top of output just like OpenCode counts them

Tokens are split into uncached input and cache reads and cache writes and output. Unknown values stay unknown and never turn into zero. When two independent totals disagree the report shows both and the gap. Time that parallel subagents share is never counted twice. The full method is in `skills/tally/references/accounting.md`.

Prices come from the official Anthropic and OpenAI pricing pages as checked on 16 December 2026. When the agent recorded its own cost like OpenCode does then the report shows it next to the estimate and never mixes the two.

</details>

<details>
<summary>More ways to install it and how to remove it</summary>

tally is one folder: `skills/tally`. Every way to install it ends with a copy of that folder in one of these places:

| Agent | For one project | For all your projects |
|---|---|---|
| Claude Code | `.claude/skills/tally/` | `~/.claude/skills/tally/` |
| Codex | `.agents/skills/tally/` | `~/.agents/skills/tally/` |
| OpenCode | `.opencode/skills/tally/` | `~/.config/opencode/skills/tally/` |

OpenCode also reads the Claude Code and Codex folders. On Windows `~` is your user folder.

* Copy the folder by hand if you like.
* The installer takes `--scope project --project-dir <folder>` for a single project. Without `--yes` it only prints its plan. It never edits your agent settings.
* The skills CLI should work too: `npx skills add jaswanthkarjalaeshwar/tally --skill tally`. I have not tried that one yet.

To remove tally run `claude plugin uninstall tally@tally` or delete the folder you copied.

Newer Codex versions hide what a skill is for. If Codex does not pick tally by itself then name it with `$tally`.

</details>

<details>
<summary>Where it was tested</summary>

* The full test suite runs on GitHub for every change. It covers Linux with Python 3.10 and 3.12 and 3.14 and it covers Windows and Mac with Python 3.13.
* Codex CLI 0.180 and OpenCode 2.2.7: live runs on 23 December 2026 passed. The agent picked the skill on its own every time and the totals and the cost matched the expected values.
* Claude Code 2.1.287: installing it as shown above works and Claude Code lists the skill. A full live run is still open.

Details are in `docs/evaluation/runtime-tests.md`. This is version 0.1.0 and an early release. An independent review found one high issue in how secrets are masked. It is fixed and a second review confirmed that. You can read it in `docs/review/`.

</details>

<details>
<summary>Working on the code</summary>

* Skill folder: `skills/tally` with `SKILL.md` and the entry script `scripts/tally.py`
* Tests: `python -m unittest discover -s tests -t .`
* Repository checks: `python tools/validate_skill.py` plus the other scripts in `tools/`
* Design notes: `docs/architecture/` and the threat model in `docs/security/threat-model.md`

Issues and pull requests are welcome. Read `CONTRIBUTING.md` first.

</details>

## Words used here

| Word | What it means |
|---|---|
| Agent | An AI program that does work for you. It reads files and writes code and runs commands |
| Skill | A folder that teaches an agent something new. tally is one |
| Session | One conversation with an agent from start to end |
| Log | The file where an agent writes down everything that happened in a session |
| Token | A small piece of text. AI companies count and charge by it |
| Cache | Text the AI provider keeps ready for a short time so that reading it again costs less |
| Tool result | What the agent gets back after it reads a file or runs a command |

## Questions and bugs

Open an issue and tell me what happened. Please never attach a real session log because it can contain code and secrets. Report security problems privately as described in `SECURITY.md`.

## License

MIT. You can use it and change it and share it for free. See `LICENSE`.
