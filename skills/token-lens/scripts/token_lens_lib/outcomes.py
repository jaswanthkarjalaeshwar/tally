"""Outcome ledgers (for example a Proof verification ledger). Untrusted input.

Only status values are counted; no text from the ledger is used or shown.
"""

import json
import os
import re

from .errors import UsageError
from .inputs import check_input_file

STATUSES = ("verified", "partially_verified", "failed", "blocked", "untested", "not_applicable")
MAX_BYTES = 16 * 1024 * 1024


def _norm(status):
    if not isinstance(status, str):
        return None
    s = re.sub(r"[\s\-]+", "_", status.strip().lower())
    return s if s in STATUSES else "other"


def load(path):
    real, size = check_input_file(path, MAX_BYTES)
    try:
        with open(real, "r", encoding="utf-8", errors="replace") as fh:
            doc = json.load(fh)
    except ValueError:
        raise UsageError("outcomes file is not valid JSON")
    items = None
    if isinstance(doc, dict):
        for key in ("claims", "ledger", "outcomes", "results", "items"):
            if isinstance(doc.get(key), list):
                items = doc[key]
                break
    elif isinstance(doc, list):
        items = doc
    if items is None:
        raise UsageError("outcomes file has no claims/ledger/outcomes list")
    counts = dict.fromkeys(STATUSES + ("other",), 0)
    total = 0
    for it in items[:100000]:
        if not isinstance(it, dict):
            continue
        st = _norm(it.get("status") if "status" in it else it.get("verification_status"))
        if st is None:
            continue
        counts[st] += 1
        total += 1
    return {
        "source": os.path.basename(path),
        "declared_schema": doc.get("schema")[:60] if isinstance(doc, dict) and isinstance(doc.get("schema"), str) else None,
        "basis": "user_claim",
        "trusted": False,
        "note": "Supplied ledger statuses are counted as given and not verified by TokenLens.",
        "statuses": {k: v for k, v in counts.items() if v},
        "total": total,
        "verified": counts["verified"],
    }
