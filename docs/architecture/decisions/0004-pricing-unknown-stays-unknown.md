# 0004 Exact model matching; unknown prices stay unknown

Status: accepted (2026-12-16)

Decision: model ids are normalized (prefixes, date and version suffixes removed) and must match a
table entry or alias exactly. No prefix guessing, so a new model is never priced as an older one.
Missing dimensions leave the record unpriced. Entries without `effective_from` are assumed valid
within 90 days of their verification date, with warnings outside that window.

Consequences: estimates may be incomplete, and say so, rather than silently wrong.
