"""Privacy-conscious fingerprints for repeated-operation detection.

Internally, values are reduced to a domain-separated SHA-256 digest that is
kept in memory only and used for equality. Anything written to a report is
an HMAC-SHA256 of that digest under a per-run salt, so report fingerprints
cannot be compared across runs (or brute-forced from a dictionary of common
paths) unless the user supplies the same --fingerprint-salt.
"""

import hashlib
import hmac
import os
import re

_SEP = re.compile(r"[\\/]+")


def normalize_path(path):
    """Normalize a tool-supplied path for equality checks (not for filesystem access)."""
    if not isinstance(path, str):
        return ""
    p = _SEP.sub("/", path.strip())
    if len(p) > 1 and p.endswith("/"):
        p = p[:-1]
    return p


def internal(kind, value):
    """Domain-separated digest of a value; never written to reports."""
    if value is None:
        value = ""
    if not isinstance(value, (str, bytes)):
        value = repr(value)
    if isinstance(value, str):
        value = value.encode("utf-8", "replace")
    h = hashlib.sha256()
    h.update(kind.encode("ascii", "replace"))
    h.update(b"\x00")
    h.update(value)
    return h.digest()


class Fingerprinter:
    def __init__(self, salt=None):
        if salt is None:
            salt = os.urandom(32)
            self.salt_source = "random"
        elif isinstance(salt, str):
            salt = salt.encode("utf-8")
            self.salt_source = "provided"
        else:
            self.salt_source = "derived"
        self._salt = salt

    def set_derived_salt(self, salt_bytes):
        self._salt = salt_bytes
        self.salt_source = "derived"

    def public(self, digest):
        """Report-safe fingerprint (16 hex chars) of an internal digest."""
        if digest is None:
            return None
        return hmac.new(self._salt, digest, hashlib.sha256).hexdigest()[:16]
