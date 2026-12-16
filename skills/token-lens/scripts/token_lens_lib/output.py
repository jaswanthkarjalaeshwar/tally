"""Atomic output writes. Only explicit output paths are written."""

import json
import os
import tempfile

from .errors import UsageError
from .inputs import credential_reason


def write_atomic(path, text, overwrite=False):
    if not path:
        raise UsageError("empty output path")
    reason = credential_reason(path)
    if reason:
        raise UsageError("refusing to write output into a credential location: %s" % reason)
    target = os.path.abspath(path)
    if os.path.isdir(target):
        raise UsageError("output path is a directory: %s" % path)
    if os.path.exists(target) and not overwrite:
        raise UsageError("output exists: %s (pass --overwrite to replace it)" % path)
    directory = os.path.dirname(target) or "."
    if not os.path.isdir(directory):
        raise UsageError("output directory does not exist: %s" % directory)
    fd, tmp = tempfile.mkstemp(prefix=".tokenlens-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def to_json(report):
    return json.dumps(report, indent=2, sort_keys=False, ensure_ascii=False, default=str) + "\n"
