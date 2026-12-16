# 0003 Enforce the OpenCode table allowlist with an SQLite authorizer

Status: accepted (2026-12-16)

Context: the OpenCode database also holds credential and account tables.

Decision: open with `mode=ro` and install `set_authorizer` that allows reads of explicit columns
of `session_v2`, `session_message` and `session_part` only, plus schema lookups, and denies every
other read and every write. Queries list columns explicitly.

Consequences: a coding mistake that queries another table fails inside SQLite instead of leaking
data. Tests prove the decoy tables cannot be read through the connection.
