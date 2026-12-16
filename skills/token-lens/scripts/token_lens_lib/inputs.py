"""Input handling: path safety, bounded JSONL streaming, format detection."""

import hashlib
import json
import os
import stat

from .errors import BlockedError, InputError, UsageError

SALT_DOMAIN = b"token-lens-salt-v1\x00"

_CREDENTIAL_DIRS = {
    ".ssh", ".aws", ".gnupg", ".gpg", ".docker", ".kube", ".azure", ".gcloud",
    "keychains", ".password-store", ".1password", "credentials",
}
_CREDENTIAL_FILES = {
    ".netrc", "_netrc", ".npmrc", ".pypirc", ".git-credentials", "id_rsa", "id_ed25519",
    "id_ecdsa", "id_dsa", "login data", "cookies", "key4.db", "logins.json",
    "credentials.json", "credentials.db", "access_tokens.db",
}
_BROWSER_MARKERS = (("google", "chrome", "user data"), ("mozilla", "firefox", "profiles"),
                    ("microsoft", "edge", "user data"), ("bravesoftware", "brave-browser"))
_ENV_ALLOWED = {".env.example", ".env.sample", ".env.template"}


def _parts_lower(path):
    norm = os.path.normcase(os.path.abspath(path)).replace("\\", "/")
    return [p.lower() for p in norm.split("/") if p]


def credential_reason(path):
    """Return a reason string if path points into a credential store, else None."""
    parts = _parts_lower(path)
    if not parts:
        return None
    name = parts[-1]
    for p in parts[:-1]:
        if p in _CREDENTIAL_DIRS:
            return "path is inside a credential store directory (%s)" % p
    if name in _CREDENTIAL_FILES:
        return "file name matches a credential store (%s)" % name
    if name == ".env" or (name.startswith(".env.") and name not in _ENV_ALLOWED):
        return "environment files (.env) are never read"
    joined = "/".join(parts)
    for marker in _BROWSER_MARKERS:
        if all(m in joined for m in marker):
            return "path is inside a browser profile"
    return None


def is_broad_root(path):
    """True for filesystem roots and the user's home directory."""
    real = os.path.realpath(path)
    home = os.path.realpath(os.path.expanduser("~"))
    if os.path.normcase(real) == os.path.normcase(home):
        return True
    parent = os.path.dirname(real)
    return parent == real


def check_input_file(path, max_bytes):
    """Validate a user-supplied input path. Raises BlockedError/UsageError/InputError."""
    if not isinstance(path, str) or not path:
        raise UsageError("empty input path")
    path = os.path.expanduser(path)
    reason = credential_reason(path)
    if reason is None and os.path.exists(path):
        reason = credential_reason(os.path.realpath(path))
    if reason:
        raise BlockedError("refused input %r: %s" % (os.path.basename(path), reason), code="credential_path")
    if not os.path.exists(path):
        raise UsageError("input not found: %s" % path)
    if os.path.isdir(path):
        raise UsageError("input is a directory: %s. Pass session files explicitly; "
                         "use 'discover' to list candidate files." % path)
    st = os.stat(path)
    if not stat.S_ISREG(st.st_mode):
        raise BlockedError("refused input %r: not a regular file" % os.path.basename(path),
                           code="not_regular_file")
    if st.st_size > max_bytes:
        raise InputError("input %r is %d bytes, above --max-file-bytes %d"
                         % (os.path.basename(path), st.st_size, max_bytes), code="file_too_large")
    return os.path.realpath(path), st.st_size


def safe_child_file(root, candidate):
    """Return (ok, reason) for a discovered file that must stay inside root without symlinks."""
    try:
        st = os.lstat(candidate)
    except OSError as exc:
        return False, "cannot stat: %s" % exc.__class__.__name__
    if stat.S_ISLNK(st.st_mode):
        return False, "symbolic link not followed"
    if not stat.S_ISREG(st.st_mode):
        return False, "not a regular file"
    real_root = os.path.normcase(os.path.realpath(root))
    real = os.path.normcase(os.path.realpath(candidate))
    if real != real_root and not real.startswith(real_root.rstrip("\\/") + os.sep):
        return False, "resolves outside the session directory"
    if getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
        return False, "reparse point not followed"
    return True, None


def display_ref(path, base_dir=None):
    """Privacy-preserving display reference: basename, or a path relative to base_dir."""
    if base_dir:
        try:
            rel = os.path.relpath(path, base_dir)
            if not rel.startswith(".."):
                return rel.replace("\\", "/")
        except ValueError:
            pass
    return os.path.basename(path)


class LineReader:
    """Stream a JSONL file line by line with byte caps, hashing and corruption counts."""

    def __init__(self, inp, budget, coverage, warnings):
        self.inp = inp
        self.budget = budget
        self.coverage = coverage
        self.warnings = warnings
        self.complete = True

    def __iter__(self):
        inp, budget, cov = self.inp, self.budget, self.coverage
        cap = budget.max_line_bytes
        sha = hashlib.sha256()
        ckey = hashlib.sha256(SALT_DOMAIN)
        lineno = 0
        nbytes = 0
        first = True
        with open(inp.path, "rb") as fh:
            while True:
                raw = fh.readline(cap + 1)
                if not raw:
                    break
                sha.update(raw)
                ckey.update(raw)
                nbytes += len(raw)
                lineno += 1
                cov.lines_total += 1
                if len(raw) > cap and not raw.endswith(b"\n"):
                    # Oversized line: consume the remainder without keeping it.
                    while True:
                        chunk = fh.readline(cap + 1)
                        if not chunk:
                            break
                        sha.update(chunk)
                        ckey.update(chunk)
                        nbytes += len(chunk)
                        if chunk.endswith(b"\n"):
                            break
                    cov.oversized_lines += 1
                    if len(cov.corrupted_refs) < 20:
                        cov.corrupted_refs.append("%s:L%d (oversized)" % (inp.id, lineno))
                    continue
                if first:
                    first = False
                    if raw.startswith(b"\xef\xbb\xbf"):
                        raw = raw[3:]
                stripped = raw.strip()
                if not stripped:
                    cov.blank_lines += 1
                    continue
                if not budget.charge_event():
                    self.complete = False
                    break
                try:
                    obj = json.loads(stripped.decode("utf-8", "replace"))
                except ValueError:
                    cov.corrupted_lines += 1
                    if len(cov.corrupted_refs) < 20:
                        cov.corrupted_refs.append("%s:L%d" % (inp.id, lineno))
                    continue
                except RecursionError:
                    cov.corrupted_lines += 1
                    continue
                if not isinstance(obj, dict):
                    cov.non_object_records += 1
                    continue
                cov.records_parsed += 1
                yield lineno, obj
        budget.charge_bytes(nbytes)
        inp.bytes = nbytes
        if self.complete:
            inp.sha256 = sha.hexdigest()
            inp.content_key = ckey.digest()
            inp.status = "read"
        else:
            inp.sha256 = None
            inp.status = "partial"
            inp.note = "read stopped at a budget limit; file not fully hashed"


def hash_file(path, max_bytes):
    sha = hashlib.sha256()
    ckey = hashlib.sha256(SALT_DOMAIN)
    total = 0
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                return None, None
            sha.update(chunk)
            ckey.update(chunk)
    return sha.hexdigest(), ckey.digest()


# ---------------------------------------------------------------- detection

CLAUDE_TYPES = {"assistant", "user", "system", "attachment", "api-request", "api-request-route",
                "api-request-blob", "api-request-shape", "data-flow-records", "last-prompt",
                "custom-title", "bridge-session", "atis-latch", "agent-name", "relocated",
                "summary", "file-history-snapshot"}
CODEX_TYPES = {"session_meta", "turn_context", "response_item", "event_msg", "token_usage_record",
               "compacted", "world_state"}
SQLITE_MAGIC = b"SQLite format 3\x00"


def sniff(path, max_lines=50, max_bytes=2 * 1024 * 1024):
    """Detect the trace format from a bounded prefix. Returns a dict."""
    result = {"format": "unknown", "provider": None, "confidence": "low", "signals": {}}
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
            if head == SQLITE_MAGIC:
                result.update(format="sqlite", provider="opencode", confidence="medium")
                return result
            fh.seek(0)
            claude = codex = other = 0
            lines = 0
            read = 0
            first_char = None
            while lines < max_lines and read < max_bytes:
                raw = fh.readline(max_bytes - read + 1)
                if not raw:
                    break
                read += len(raw)
                s = raw.strip()
                if s.startswith(b"\xef\xbb\xbf"):
                    s = s[3:]
                if not s:
                    continue
                if first_char is None:
                    first_char = s[:1]
                lines += 1
                try:
                    obj = json.loads(s.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if not isinstance(obj, dict):
                    other += 1
                    continue
                t = obj.get("type")
                if t in CODEX_TYPES and isinstance(obj.get("payload"), dict):
                    codex += 1
                elif t in CLAUDE_TYPES and ("sessionId" in obj or "uuid" in obj or "message" in obj):
                    claude += 1
                elif "resourceSpans" in obj or "resource_spans" in obj:
                    result.update(format="json", provider="otel", confidence="medium")
                    return result
                elif "messages" in obj and ("info" in obj or "session" in obj):
                    result.update(format="json", provider="opencode-export", confidence="medium")
                    return result
                else:
                    other += 1
            result["signals"] = {"claude_code_lines": claude, "codex_lines": codex, "other_lines": other,
                                 "lines_sampled": lines}
            if lines == 0 and first_char in (b"{", b"["):
                # A single large JSON document; peek at its keys.
                fh.seek(0)
                prefix = fh.read(4096).decode("utf-8", "replace")
                if "resourceSpans" in prefix:
                    result.update(format="json", provider="otel", confidence="low")
                elif '"messages"' in prefix:
                    result.update(format="json", provider="opencode-export", confidence="low")
                return result
            if claude > codex and claude >= max(1, other):
                result.update(format="jsonl", provider="claude-code",
                              confidence="high" if claude >= 3 else "medium")
            elif codex > claude and codex >= max(1, other):
                result.update(format="jsonl", provider="codex",
                              confidence="high" if codex >= 3 else "medium")
            elif lines:
                result.update(format="jsonl", provider=None, confidence="low")
    except OSError as exc:
        result["error"] = exc.__class__.__name__
    return result
