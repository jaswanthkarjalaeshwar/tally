# 0002 Metadata-only analysis by default

Status: accepted (2026-12-16)

Decision: detectors use sizes, counts, timestamps and fingerprints. Message text, tool input and
tool output are never written to reports unless `--content-analysis` is passed, and then only as
sanitized, redacted excerpts of at most 240 characters. File paths need `--show-paths`.

Consequences: near-duplicate delegation detection and instruction scanning require content mode.
Fingerprints still reveal repetition patterns, which is documented.
