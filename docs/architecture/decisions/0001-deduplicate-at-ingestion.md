# 0001 Deduplicate usage at ingestion with a shared index

Status: accepted (2026-12-16)

Context: Claude Code repeats usage on every line of one response; resumed or forked files copy
earlier lines; Codex may write duplicate records.

Decision: adapters compute a dedupe key per usage record and add it through one index shared by
all sessions in a run. Duplicates are counted and never enter totals. Disagreeing duplicates keep
the larger record (streamed partial lines), except cumulative deltas, which keep the smaller one
(re-based at a file boundary).

Consequences: totals are correct regardless of input order for identical duplicates; disagreeing
duplicates are reported as warnings so a reviewer can check them.
