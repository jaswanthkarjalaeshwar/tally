# TokenLens independent release review (2026-12-16)

Reviewed: repository `token-lens` at commit 52c2d79 (8 commits), skill folder `skills/token-lens`.

Method: I read the code paths that produce numbers and reports, ran the suite on both local
interpreters, and ran the CLI under `python -I` on synthetic adversarial traces written for this
review. Expected values were computed by hand from the trace contents, not taken from the
implementation. The generators are outside the repository in
a local scratch folder
(`gen_cc.py`, `gen_cx.py`, `gen_oc.py`, `gen_inj.py`, `run.py`, `scan.py`, `sqlprobe.py`, `perf.py`).
That folder is temporary, so each finding below also describes its trace. No network, no package
installs, no real agent logs. I found no instructions aimed at a reviewer in the files I read.

## Verdict

Not release-ready as committed. There are no critical defects. One high-severity privacy defect
(H1, secret redaction) and five medium accounting defects should be fixed first. After that,
version 0.1.0 can be released as experimental, as the README already says.

Counts: critical 0, high 1, medium 6, low 12.

## Definition of done (release checklist)

| # | Item | Verdict | Evidence |
|---|---|---|---|
| 1 | SKILL.md validates against the specification | Met | `tools/validate_skill.py` prints "valid". Checked by hand against the Agent Skills specification and its reference validator: the only keys are name, description, license, compatibility and metadata; name `token-lens` matches the folder and the pattern; description is 656 characters, compatibility 146; body is 107 lines (about 1,600 tokens); every `references/` path exists. |
| 2 | Deterministic core performs the advertised minimum | Partly met | Claude Code, OpenCode, Codex-records and Codex-cumulative totals matched hand calculations on normal traces. M1 to M5 give wrong or misleadingly "complete" numbers in edge cases. |
| 3 | Essential tests execute successfully | Met | 75 tests, OK (1 skipped) on Python 3.14.4 (55.8 s) and 3.13.14 (55.9 s). |
| 4 | Security boundary tests present and executed | Partly met | Tests exist and run. The symlink-escape test is skipped on this Windows machine. The redaction test only uses secrets with a space before them, so H1 goes undetected (M6). |
| 5 | Invalid and incomplete input handled predictably | Partly met | Corrupted, truncated and oversized lines give `partial`. A credential path or `.env` exits 3 with a blocked report. A directory is a usage error. A swapped-view SQLite database fails closed. But unknown Codex fields become 0 (M1), and unknown counts are priced as 0 (M4). |
| 6 | Evidence-backed structured output | Met | Every finding's evidence ids resolve in `evidence[]`. The reports validate against the shipped schema (the suite checks this). `--deterministic` JSON was byte-identical across runs and across 3.13 and 3.14. |
| 7 | Installation instructions accurate | Met | README paths match the Claude Code, Codex and OpenCode skill documentation. `tools/install_skill.py` does a dry run by default, installs only with `--yes`, and refused to replace a modified copy without `--force` (exit 1). The marketplace name is `token-lens`, not the reserved name. The `npx skills` and plugin routes cannot be verified without a remote. |
| 8 | Operates independently | Met | I copied `skills/token-lens` to `...\inst ållé 空白\skills dir\` and ran capabilities, analyze and `pricing show` with `python -I` and `py -3.13 -I` from another working directory. Both gave identical totals and cost. There are no cross-skill imports and no third-party imports, and every file parses with `feature_version=(3, 10)`. |
| 9 | Limitations documented | Met | README, SKILL.md and `references/accounting.md` list the limits. Two consequences are understated: M2 is documented as "applied per increment" without saying that this overstates cost, and threat-model.md:34 calls redaction misses "unusual formats". |
| 10 | Compatibility claims reflect evidence | Met | The three hosts are "Documented but untested". Only the direct CLI on Windows with 3.13 and 3.14 is "Tested", backed by the suite. The OpenCode line "Verified against OpenCode source" could not be reproduced offline (see L12). |
| 11 | Independent review completed | Met (this document) | The findings below are open. |
| 12 | No known critical defect unresolved | Met | No critical defect found. H1 (high) is open. |

## Findings

### High

H1. Secret redaction misses the most common assignment forms, and content-analysis reports print them.
- Where: `skills/token-lens/scripts/token_lens_lib/sanitize.py:36-38`. The `secret-assignment` pattern
  needs a word boundary before the keyword, so `DB_PASSWORD=`, `MY_API_KEY=`,
  `AWS_SECRET_ACCESS_KEY=` and `PGPASSWORD=` never match. Also `sanitize.py:27-33`: the leading `\b`
  on the AWS, GitHub, Slack, Stripe, Google and JWT patterns fails when the token follows a letter,
  digit or underscore. Identifiers go through the same patterns via `safe_label` (`sanitize.py:124-135`).
- Repro 1 (direct): `redact()` returns each of these unchanged, with 0 redactions:
  `DB_PASSWORD=hunter2hunter2`, `MY_API_KEY=abcdef1234567890`,
  `export AWS_SECRET_ACCESS_KEY=<40 characters>`, `PGPASSWORD=s3cretpass psql -h db`,
  `--password hunter2hunter2`, `mysql -u root -phunter2hunter2`,
  `Authorization: Basic dXNlcjpwYXNzd29yZDEyMw==`, `idAKIA` followed by 16 uppercase letters.
- Repro 2 (end to end): a Claude Code trace with one Bash call
  `{"command": "PGPASSWORD=s3cretpass99 pg_dump -h db app"}` whose result is 80,000 characters.
  `analyze <trace> --content-analysis --detail full` prints evidence `E-11f1de0b275f` with the excerpt
  `{"command":"PGPASSWORD=s3cretpass99 pg_dump -h db app"}` in both Markdown and JSON.
- Repro 3 (default metadata-only mode): a subagent id written as `"sub"` + U+202E + `"ghp_"` + 36
  letters. The bidi mark is stripped first, which leaves `subghp_...`, and that value appears
  unredacted in `coordination.subagents[0].agent` of the JSON report.
- Why high: SKILL.md, the README and security-privacy.md promise "sanitized, redacted" excerpts, and
  the project conventions require redaction of "generic password/secret/token assignments". Shell
  commands and `.env`-style lines are exactly where those secrets appear in agent traces.
- Fix: match the keyword as the end of an identifier, for example
  `(?i)\b[A-Za-z0-9_.-]*?(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|client[_-]?secret|auth)\s*[:=]\s*['"]?[^\s'"]{6,}`.
  Add `--password VALUE`, mysql's `-pVALUE` and `Basic <base64>`. Use `(?<![A-Za-z0-9])` or no
  anchor on the distinctive prefixes (`ghp_`, `AKIA`, `xox`, `eyJ`). Put these exact strings,
  without surrounding spaces, into `tests/test_security.py`. Also correct threat-model.md:34.

### Medium

M1. Codex cumulative path turns missing fields into zero.
- Where: `adapters/codex.py:362` (`as_count(tot.get(k)) or 0`).
- What: when `total_token_usage` lacks `cached_input_tokens` or `reasoning_output_tokens`, the report
  says cache_read 0 and reasoning 0, and `unknown_fields` does not list them. This contradicts
  accounting.md:23 ("Unknown values stay null").
- Repro: a rollout with token_count totals `{input_tokens:1000, output_tokens:100}` and then
  `{input_tokens:1500, output_tokens:150}`. The tool reports `cache_read: 0, reasoning: 0,
  unknown_fields: {cache_write: 2}`. Expected: cache_read and reasoning null.
- Fix: track whether each key is present. A key missing from either event gives a None delta.

M2. Long-context surcharge is applied to aggregated Codex cumulative deltas.
- Where: `pricing.py:186-190` tests the threshold on `usage.prompt_total()`. The input comes from
  `adapters/codex.py:380-384`, where one `usage_increment` can cover several requests. accounting.md:65-66
  states "applied per increment" but does not say this can overstate cost, and the report raises no
  warning.
- Repro: gpt-5.6-luna, cumulative input 150,000 and then 450,000, with last_token_usage 150,000 each
  time, so the second delta lumps two 150K requests. The tool reports `total_usd 0.1524` and
  `modifiers_applied {long_context: 1}`. Hand calculation with every request under 272,000 tokens:
  (450,000 x 0.20 + 1,500 x 1.20) / 1e6 = 0.0918 USD. The tool overstates by 66%.
- Fix: do not apply per-request thresholds to `usage_increment`, or decide from last_token_usage.
  When a delta is larger than its last_token_usage, add an assumption note.

M3. Partial token_usage_record coverage silently understates Codex totals.
- Where: `adapters/codex.py:445-455` (records win whenever any record exists), `analyze.py:114` (the
  state stays complete), `analyze.py:224-228` (the only signal is a cross_check_gap warning).
- Repro: the first response has only token_count (cumulative 1,000/100). The second has a
  token_usage_record (500/50) and cumulative 1,500/150. The tool reports input 500 and output 50,
  status complete, and `estimate.complete: true`, while the cumulative total in the same file is
  three times larger.
- Fix: when records and the cumulative total disagree by more than a small tolerance, use the
  cumulative method (or report both), set status partial, and name the method in the Markdown
  Tokens section.

M4. Unknown token counts are priced as zero and the estimate still says complete.
- Where: `pricing.py:209-216` (`if not tokens: return` treats None like 0) and `pricing.py:325`.
  The Markdown table (`render.py:105-113`) prints known-only sums with no marker.
- Repro: a Claude Code trace with one request whose usage is only `{output_tokens: 50}` and one normal
  request (input 100, output 10). The report shows `input_uncached 100` and
  `unknown_fields {input_uncached: 1, cache_read: 1, cache_write: 1}`, yet `estimate.complete: true`
  and `lower_bound: false`. The Markdown shows "Input, uncached | 100" with no caveat.
- Fix: a record whose prompt or output count is unknown makes the estimate a lower bound (or leaves
  the record unpriced). In Markdown, write for example "100 (1 record unknown)".

M5. The same trace supplied twice doubles tool statistics and creates false findings.
- Where: `adapters/__init__.py:27-75` does not deduplicate inputs by content hash, and Codex tool calls
  are appended without deduplication (`adapters/codex.py:258-263`).
- Repro: a Codex rollout plus an identical copy in another folder. Usage is correctly counted once,
  with a `duplicate_usage_across_inputs` warning. But `tools.calls` goes from 2 to 4, `retries` from
  0 to 1, and a `duplicate_read` finding appears that the single-file run does not produce.
- Fix: skip an input whose content hash matches an earlier input and record it in
  `coverage.skipped`. Deduplicate tool calls by (session, call_id) across inputs.

M6. Test adequacy gaps let H1 and M1 to M5 through.
- `tests/test_security.py:200-205` only tests secrets surrounded by spaces. No test covers resumed
  sessions, an interrupted (truncated) final line, cross-input duplicates (nothing asserts
  `duplicates_across_inputs`), Codex records covering only part of a session, Codex totals with
  missing keys, or long-context pricing of increments. These are failure scenarios from mission
  section 9.
- The symlink-escape test (`tests/test_security.py:60-77`) is skipped on Windows. A directory junction
  (`mklink /J`) needs no privilege and would give coverage there.
- The adapter tests do use hand-written expected values (`tests/test_adapters.py`), not values copied
  from the implementation. That part is sound.

### Low

- L1. `adapters/codex.py:366`: a dip in any one cumulative field is treated as a full reset. Repro:
  cumulative (input 1000, cached 800, output 100) and then (1500, 790, 150) gives input 2,500 against
  1,500 true. The verified trace facts (`docs/research/trace-formats.md`) report no such dips, but decide resets on input or total only, and warn.
- L2. `adapters/claude_code.py:266-276`: lines of one response that differ in key availability are
  counted twice. Repro: two lines of `msg_H1`, one with requestId and one without, give 2 records and
  input 2,000 (1,000 true), with no warning. The verified trace facts ask for a warning on fallback, but only a
  counter is kept. Key on message.id when it is present.
- L3. `adapters/codex.py:111-113`: every non-zero exit counts as a tool error. `rg` and `grep` exit 1
  means "no matches", so error rates and repeated-failure findings are inflated. Repro: `rg TODO src`
  with output "Exit code: 1" is counted as an error.
- L4. Claude Code resumed copies: usage is deduplicated across files, but tool calls and the timeline
  are not. Repro: session D (one Read and two requests) and session E (D's lines with new uuids, plus
  one request) give 3 records (correct) and 2 tool calls (1 true). This depends on how Claude Code
  writes resumed files, which the verified trace facts do not cover.
- L5. `extra_commands.py:420-446`: `discover --provider codex` without `--match-cwd` lists the most
  recent rollouts of every project as "candidates". Repro: a store with sessions from
  `C:/other/project` and `C:/private/clientX`, discovered for `C:/my/project`, listed both. A note
  says so. Consider making `--match-cwd` the default for Codex (it reads only first lines).
- L6. `extra_commands.py:86-91`: compare and forecast call `_is_json_doc()`, which opens the file and
  reads 4 KB before `check_input_file()` applies the credential-store refusal. The content is not
  output, but a refused path should not be opened. Run the check first.
- L7. `inputs.py:67-83`: symlinks in explicitly named input paths are followed (`os.stat`,
  `realpath`), and only the resolved path is checked, against the credential list. the project conventions say
  not to follow symlinks by default. Either refuse links or document that named inputs follow them.
- L8. SQLite authorizer (`adapters/opencode.py:86-107`): every direct read of `credential` or `account`
  that I tried was denied (`SELECT`, a subquery, `IN (...)`, `pragma_table_info`, `count(*)`,
  `ATTACH`, `load_extension`, writes). However `SELECT id FROM session_v2 JOIN credential USING(id)`
  runs without an authorizer callback for `credential.id`, because SQLite does not report USING
  columns. All of the tool's SQL is fixed, so this only limits the defense in depth. Document that the
  authorizer guards the fixed queries and is not a general sandbox.
- L9. `tools/package_skill.py`: two builds on one interpreter give identical hashes (0acf94db...), but
  3.14 and 3.13 give different zips (8af96e7b... on 3.13), presumably because the zlib builds differ.
  Document that the hash depends on the Python build, or store entries uncompressed.
- L10. `analysis.py:238-248`: active time leaves out every gap longer than `--idle-gap`, including gaps
  classified `tool_call_pending` (for example a 10-minute test run). That understates active execution
  time. Report time spent waiting on a pending tool separately.
- L11. Memory grows with events. The tool streams the parse but keeps every normalized event: peak
  working set was 90 MB for a 91 MB, 90k-line trace (about 1.5 KB per event), so the default 2M-event
  budget implies about 3 GB. Throughput was about 4.5 MB/s: 455 MB and 450k lines in 100.5 s, with
  exact totals.
- L12. Docs: the README output excerpt (README.md:74-92) was edited from the real output (bold
  severity and the evidence ids are removed). threat-model.md:34 understates the redaction gaps (H1).
  The OpenCode source verification behind `reasoning_relation: "separate"` (opencode.py:3-14,
  COMPATIBILITY.md) could not be reproduced offline. The verified trace facts listed it as unverified. If it is
  wrong, OpenCode estimates are overstated by the reasoning share, so keep the source reference
  precise (file and commit).

## Verified correct

- Claude Code dedupe on (message.id, requestId). Trace: a 3-line and a 2-line response group, an exact
  duplicate line (same uuid) and a streamed partial line (output 5, then 100). Result: 2 records,
  input 30, cache_read 11,000, cache_write 1,000 (5m 600 + 1h 400, not added again), output 300,
  reasoning 50 (subset, not added), prompt 12,030, processed 12,330. Cost 0.01452 USD equals the hand
  calculation with the opus-5-5 rates and the 5m/1h write split.
- Parallel subagents. Wall clock 110 s and overall active 110 s; the 290 s agent-time sum is labelled
  as not wall clock; critical path main > s2; overlap saved 87 s. Parallel durations are never summed.
- Codex: records are deduplicated by response_id; repeated cumulative totals are skipped; a reset
  starts a new segment; cached input is a subset of input and reasoning a subset of output. Usage
  copies across inputs are counted once, with a warning.
- OpenCode (my database: two sessions, a compaction message, a message without cache fields, a child
  session). Input 740, cache_read 1,000, cache_write 50, output 134, reasoning 10 counted as
  additional, processed 1,934. Recorded cost 0.012. Per-agent session_v2 cross-checks have gap 0, and
  a 97.6% cost gap raised a warning. The estimate of 0.003145 USD matches the hand calculation.
- SQLite safety. The database file hash and mtime were unchanged after analysis, and no -wal or -shm
  files were created. A database whose `session_message` is a view over `credential` fails closed
  (exit 4). No canary from the `credential`, `account` or `title` columns reached any output in either
  mode.
- Metadata-only default. With an injected trace (secrets, a bidi mark, tag and zero-width characters,
  Markdown and HTML in tool names, model ids, subagent types, error types and entry types; plus
  prompts, tool results, cwd and gitBranch carrying canaries), no message text, tool input or output,
  path or hidden character reached JSON or Markdown, apart from the glued token in H1. In Markdown,
  injected values stay inside code spans or are backslash-escaped. Fenced excerpts cannot be closed
  early.
- Boundaries. `.ssh/id_rsa` and `.env` inputs exit 3 with a blocked report. An existing `--json-out`
  is refused (exit 2) and left untouched. A truncated final line gives `partial`, and the remaining
  records are still counted.
- No eval, exec, compile, subprocess, pickle, network modules or dynamic imports in `skills/`.
  `security_lint.py`, `check_stdlib_only.py`, `scan_secrets.py` and `validate_skill.py` all pass.
- CI (`.github/workflows/ci.yml`): `permissions: contents: read`; triggers on push to main and
  pull_request only; concurrency with cancel-in-progress; checkout and setup-python pinned to the
  exact SHAs listed in the project conventions; `persist-credentials: false`; package job with a smoke test
  from the extracted zip. CI has never run, because there is no remote.
- Repository hygiene. Commits use the maintainer's identity, and no editor or agent configuration
  files are tracked.

## Re-verification (2026-12-16)

Re-checked at commit afc747e (fixes in 604bb8d). Method: I reran my original generators and
reproductions against the current code, tried new secret shapes against H1, and ran a mutation check
on the new tests: in a scratch export of HEAD, reverting each fixed file to 52c2d79 made its tests in
`tests/test_review_regressions.py` fail (sanitize.py: 3 H1 tests; adapters/__init__.py: M5;
pricing.py: M2 and M4; adapters/codex.py: M1, M3, M5 replay, L1, L3). The repository is unchanged by
this re-check apart from this section.

Suite: 92 tests, OK (1 skipped) on Python 3.14 (63.8 s) and 3.13 (56.2 s). The skipped test is still
the symlink test, but the new junction-escape test runs on Windows and passes.

Verdict after re-verification: one high finding remains (R-H1, below). No critical findings. The
accounting defects are resolved.

### Per-finding status

| Finding | Status | Evidence |
|---|---|---|
| H1 | Partly resolved | All 8 original strings are redacted. Original repro 2 (`PGPASSWORD=s3cretpass99`) no longer appears in the content-analysis report. In metadata mode the glued `subghp_...` id is redacted, and the injection scan finds no secrets. New shapes still leak: see R-H1. |
| M1 | Resolved | Same trace: cache_read and reasoning are null and listed in `unknown_fields`; the estimate is incomplete, with an `unknown_token_counts` warning. |
| M2 | Resolved | Same trace: 0.0918 USD, equal to my hand calculation. `long_context_unresolved` warning, `lower_bound: true`. |
| M3 | Resolved | Same trace: status partial, totals from cumulative counters (input 1,500, output 150), `records_incomplete` warning. |
| M4 | Resolved | Same trace: `complete: false`, `lower_bound: true`. Markdown shows "100 (1 record unknown)" and "(incomplete: 1 record(s) with unknown token counts)". |
| M5 | Resolved | Identical copy skipped with a `duplicate_input` warning. Tool calls 2 (not 4), no false finding. |
| M6 | Resolved for the listed defects | The mutation check above shows the new tests catch them, and the junction test now covers Windows. The H1 tests do not include the R-H1 shapes. |
| L1 | Resolved | Input 1,500 (was 2,500), `cumulative_field_dip` warning. |
| L2 | Resolved | 1 record, input 1,000, keyed on message.id. |
| L3 | Resolved | `rg` exit 1 is no longer counted as an error (errors 0). |
| L4 | Partly resolved; deferral acceptable | My repro now gives 1 tool call (was 2). Prompt and timeline repeats in resumed copies are deferred, because the verified trace facts do not cover the resumed-file format. Acceptable for experimental 0.1.0. |
| L5 | Deferred; acceptable | ADR 0005 keeps discover metadata-only, and the report says that unrelated sessions are listed. I would still default Codex to `--match-cwd` later. |
| L6 | Resolved (by the new test only) | `test_l6_refused_path_is_not_opened_by_compare` passes; I did not re-run this by hand. |
| L7 | Documented; acceptable | A named input is explicit user intent, and the credential check covers both the given and the resolved path. |
| L8 | Documented; acceptable | All SQL is fixed; the authorizer is described as defense in depth, not a sandbox. |
| L9 | Resolved | `package_skill.py` gives the same sha256 (4d74fea2...) on 3.14 and 3.13. |
| L10 | Resolved (by the new test only) | `test_l10_tool_waits_reported_separately` passes; I did not re-run this by hand. |
| L11 | Partly resolved; acceptable | Default `--max-events` lowered to 1,000,000 (about 1.5 GB) and documented; a lower-memory store is deferred. |
| L12 | Partly resolved | README and threat model updated. The OpenCode source reference names files and branch but no commit. threat-model.md:34-39 now overclaims (see R-H1). |

### New findings

High

R-H1. Redaction is still bypassed by common secret shapes, two of them verified end to end.
- Where: `skills/token-lens/scripts/token_lens_lib/sanitize.py:27-45` (the `secret-assignment`,
  `password-flag` and `openai-key` patterns at lines 30, 41, 43-44) and the excerpt source,
  `adapters/base.py:136` `set_input`,
  which serializes tool inputs with `canonical_json`. Because of that serialization, any
  `"key": "value"` inside a string argument appears as `\"key\": \"value\"`. The pattern allows at
  most one quote between the key and the `:` and does not allow the backslash.
- Repro (end to end, `analyze <trace> --content-analysis --detail full`): two Bash calls, each with an
  80,000-character result. The report prints both commands unredacted:
  `{"command":"curl -u admin:hunter2hunter2 https://api.example.invalid/dump"}` and
  `{"command":"curl -X POST -d '{\"password\": \"s3cretpass77\"}' https://api.example.invalid/login"}`.
  `excerpt(canonical_json({"content": '{"api_key": "abcdef1234567890"}', ...}))` (the excerpt of a
  Write call that writes a JSON config) also keeps the key value.
- Also unredacted, by direct `redact()`: `<password>hunter2hunter2</password>`,
  `{"password" => "hunter2hunter2"}`, Azure `AccountKey=<base64>`,
  `--client-secret hunter2hunter2` (flag and value separated by a space), `sshpass -p hunter2hunter2`,
  and a glued OpenAI key in an identifier (`"sub" + "sk-proj-..."`; the `openai-key` pattern kept its
  look-behind). This last one reproduces original repro 3 with an OpenAI key instead of a GitHub token,
  in default metadata mode. Values shorter than 6 characters (`pwd=abc12`) are kept, and passphrases
  with spaces lose only their first word.
- Why high: content mode is opt-in, but excerpts are built from serialized tool inputs. So escaped
  JSON is the normal form of a nested secret there, not an unusual format, and `curl -u` is a routine
  command. threat-model.md:34-39 says glued prefixes and JSON `"password":` are covered, which is true
  only for unescaped JSON and non-OpenAI prefixes.
- Fix: redact each string leaf of the tool input before serializing it (or run `redact` on the text
  with JSON escapes undone). Allow `\\?["']` around the key and before the value. Add `-u user:pass`,
  `<key>value</key>`, `=>`, `AccountKey=`/`SharedAccessKey=`, and any `--*secret*|*token*|*password*|*key*`
  flag followed by a space and a value. Drop the look-behind on `sk-` only where a delimiter follows
  (`sk-(?:proj-|svcacct-|admin-)`) to limit false positives. Add these strings to `CASES`, and correct
  threat-model.md:34-39.

Low

R-L1. The new patterns over-redact ordinary text: `uses basic operations only` becomes
`uses basic [REDACTED:basic-auth] only`, and `author=someone` becomes
`author=[REDACTED:secret-assignment]`. This is harmless for privacy but makes excerpts harder to read.
Require base64 with a `=` pad or a length of at least 16 for `basic`, and match `auth` only as a whole
word or followed by `_`/`-`. Numeric fields such as `max_tokens=4096` are correctly left alone.

### Final check (2026-12-16)

Checked at commit 6a770ff (fix in 52bfa8c). The working tree was clean before this subsection was
added, and the earlier review text was committed unchanged (additions only). Suite: 98 tests, OK
(1 skipped) on Python 3.14 and 3.13.

Method: one Claude Code trace with 14 tool calls, each returning 80,000 characters so that its input
becomes an evidence excerpt, and a unique secret per case (generator `gen/gen_final.py` in the
reviewer's scratch folder). I scanned JSON and `--detail full` Markdown output in content-analysis and
default mode.

- R-H1: resolved for every reproduced shape. These are now redacted end to end: `curl -u user:pass`
  (`[REDACTED:curl-user]`), JSON-escaped `\"password\": \"...\"`, `<password>` XML,
  `"password" => "..."`, Azure `AccountKey=`, `--client-secret value`, `sshpass -p`, plus fresh
  shapes: a PEM block inside an escaped JSON string, an `Authorization: Bearer` value in a header map,
  a YAML `password: value` line, and a nested JSON `token`. In default mode the glued `sk-proj-...`
  subagent id no longer appears, and no secret appears in either format.
- R-L1: resolved. `uses basic operations only` and `the author=someone wrote it` stay unchanged, and
  `max_tokens=4096` is untouched.
- New, medium (R2-M1): three fresh shapes still leak, in content-analysis mode only, in JSON and
  Markdown:
  - `{"argv":["deploy","--password","<secret>"]}`: the flag and its value are separate array
    elements.
  - `{"env":[{"name":"DB_PASSWORD","value":"<secret>"}]}`, and the same Kubernetes env shape as YAML
    text, `- name: DB_PASSWORD\n  value: <secret>`. The secret word is in a sibling field.
  - The `.netrc` form `machine host login bob password <secret>` (whitespace instead of `:` or `=`).

  Rated medium, not high: content mode is opt-in, the threat model and security-privacy.md now call
  redaction best effort, and the common shapes are covered. Fix (sanitize.py and the structured
  redaction in adapters/base.py): redact the array element that follows a secret-named flag, redact a
  `value` whose sibling `name` or `key` is secret-like (JSON and YAML), and accept whitespace as the
  separator after `password`/`passwd` in netrc-style lines.

Final status: no critical or high finding remains open. Open items: R2-M1 (medium), plus the accepted
deferrals L4, L5, L7, L8, L11 and L12 for experimental 0.1.0.
