# 0005 Discover is metadata-only, with one opt-in exception for Codex

Status: accepted (2026-12-16)

Context: `discover` must list candidate sessions for one project without reading content.
Claude Code and OpenCode key sessions by project; Codex stores rollouts by date, so the project
is only visible inside the file (`session_meta.cwd`).

Decision: by default Codex discovery lists the most recent rollouts of any project and says so.
`--match-cwd` is an explicit opt-in that reads only the first line of at most 500 recent files
(capped at 1 MiB per line) and compares the `cwd` field; nothing else from the file is used or
shown, and the report marks `content_read: true`.

Consequences: the default stays metadata-only; users who want project filtering for Codex choose
the bounded read knowingly.
