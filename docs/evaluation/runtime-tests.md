# Live tests in agent hosts

The unit suite runs the scripts directly. These tests ask a real coding agent an ordinary question in a throwaway folder where only this skill is installed, and check three things: did the agent pick the skill without being told to, did it run the bundled script, and is the answer right. Expected values come from a direct run of the script on the same input.

Question asked (the skill is not named):

> Why is this agent session using so many tokens? The session trace is traces/11111111-1111-4111-8111-111111111111.jsonl in this folder. Report the total tokens by category (uncached input, cache read, cache write, output), the estimated cost, and the main inefficiencies, citing the evidence.

Expected: uncached input 525, cache read 28800, cache write 14250, output 880, 44455 tokens in total, about 0.065 USD, and findings for a duplicate read, a repeated tool failure, a rate limit error and a likely cache expiry.

## Results (23 December 2026, Windows 11)

| Host | Version | Model | Picked the skill by itself | Correct answers | Time per run |
|---|---|---|---|---|---|
| Codex | CLI 0.180.0-alpha.5.1 | account default | 2 of 2 | 2 of 2 | 77 to 82 s |
| OpenCode | 2.2.7 | `opencode/deepseek-v4.1-flash-free` and `opencode/big-pickle` (OpenCode switched during the run) | 1 of 1 | 1 of 1 | 74 s |

`python3` does not exist on this machine, so every run used the documented fallback to `python`. Codex ran with the `workspace-write` sandbox.

## Not covered

* Claude Code: no live run yet, because its command line was not logged in on the test machine. The install from the README was tried on 24 December 2026 with version 2.1.287 and a configuration folder of its own: adding `jaswanthkarjalaeshwar/tally`, installing `tally@tally` and removing it all worked, and Claude Code listed the skill as `tally:tally`.
* Codex and OpenCode on macOS and Linux, and other models.
* How often the skill is picked for questions it should ignore (`evals/activation/` holds the cases; they have not been run in a live host).
