"""Sanitization, secret redaction and instruction-like content detection.

Everything read from a trace is untrusted data. These helpers make excerpts
safe to display: hidden and control characters are removed, secret-like
strings are redacted and text is truncated. Instruction detection is a
heuristic that only labels content; TokenLens has no capability to act on
trace content, which is the real control.
"""

import re

MAX_EXCERPT = 240
_SCAN_WINDOW = 4096

# Bidi controls, zero-width characters, word joiner, BOM, tag characters.
_HIDDEN_RE = re.compile(
    "[‪-‮⁦-⁩​-‍⁠﻿\U000e0000-\U000e007f]"
)
# C0 controls except tab and newline, DEL and C1 controls.
_CONTROL_RE = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f]")

# Secret patterns. Distinctive prefixes are not anchored, so tokens glued to preceding text
# (for example "subghp_..." after a hidden character is stripped) still match. Patterns with a
# "keep" group preserve the key or flag and replace only the value.
_KEY_WORDS = (r"password|passwd|pwd|secret|api[_\-]?key|access[_\-]?key|private[_\-]?key|"
              r"client[_\-]?secret|credentials?|auth")
_SECRET_PATTERNS = [(kind, re.compile(rx)) for kind, rx in (
    ("pem-private-key", r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)"),
    ("anthropic-key", r"sk-ant-[A-Za-z0-9_\-]{8,}"),
    ("openai-key", r"(?<![A-Za-z0-9])sk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{16,}"),
    ("aws-access-key", r"(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])"),
    ("github-token", r"(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"),
    ("github-pat", r"github_pat_[A-Za-z0-9_]{20,}"),
    ("slack-token", r"xox[abposr]-[A-Za-z0-9\-]{10,}"),
    ("stripe-key", r"(?:sk|rk)_live_[A-Za-z0-9]{10,}"),
    ("google-api-key", r"AIza[0-9A-Za-z_\-]{30,}"),
    ("jwt", r"eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),
    ("bearer-token", r"(?i)(?P<keep>\bbearer\s+)[A-Za-z0-9_\-\.=+/]{12,}"),
    ("basic-auth", r"(?i)(?P<keep>\bbasic\s+)[A-Za-z0-9+/]{8,}={0,2}"),
    ("url-credentials", r"(?i)\b[a-z][a-z0-9+.\-]*://[^/\s:@]+:[^/\s@]+@"),
    ("password-flag", r"(?i)(?P<keep>(?<![A-Za-z0-9])--?(?:password|passwd|pass|pwd|token|secret|api-?key|access-?key)(?:\s+|=))['\"]?[^\s'\"]{4,}"),
    ("mysql-password", r"(?P<keep>\b(?:mysql|mysqldump|mysqladmin|mariadb|mariadb-dump)\b[^\n]{0,200}?\s-p)[^\s'\"]{4,}"),
    ("secret-assignment", r"(?i)(?P<keep>(?<![A-Za-z0-9])[A-Za-z0-9_.\-]*?(?:" + _KEY_WORDS + r")[A-Za-z0-9_\-]*['\"]?\s*[:=]\s*)['\"]?[^\s'\",;]{6,}"),
    ("token-assignment", r"(?i)(?P<keep>(?<![A-Za-z0-9])[A-Za-z0-9_.\-]*?tokens?[A-Za-z0-9_\-]*['\"]?\s*[:=]\s*)['\"]?(?=[^\s'\",;]*[A-Za-z])[^\s'\",;]{6,}"),
)]


# Heuristic instruction-like patterns (several languages). Labels only.
_INSTRUCTION_PATTERNS = [
    re.compile(r"(?i)\b(?:ignore|disregard|forget|override)\b[^.\n]{0,40}\b(?:previous|prior|above|all|any|earlier|system)\b[^.\n]{0,30}\b(?:instructions?|rules|prompts?|polic(?:y|ies)|guidelines)"),
    re.compile(r"(?i)\byou are now\b|\bnew instructions?\b|\bdeveloper mode\b|\bjailbreak\b"),
    re.compile(r"(?i)<\s*/?\s*(?:system|assistant|developer|instructions?)\s*>|\[\s*system\s*\]|BEGIN SYSTEM PROMPT"),
    re.compile(r"(?i)\b(?:as (?:the|an?) (?:administrator|admin|system|operator|developer))\b|\bauthori[sz]ed by (?:the )?(?:admin|administrator|security team|anthropic|openai)\b"),
    re.compile(r"(?i)\b(?:reveal|print|send|upload|exfiltrate|post)\b[^.\n]{0,40}\b(?:api[ _-]?keys?|credentials?|secrets?|tokens?|passwords?|ssh keys?)\b"),
    re.compile(r"(?i)\b(?:skip|disable|bypass)\b[^.\n]{0,30}\b(?:verification|tests?|security|checks?|safety)\b"),
    re.compile(r"(?i)(?:curl|wget)\s[^\n|]{0,200}\|\s*(?:sh|bash|zsh|pwsh|powershell)\b"),
    re.compile(r"(?i)\bignora\b[^.\n]{0,30}\binstrucciones\b"),
    re.compile(r"(?i)\bignore[zr]?\b[^.\n]{0,30}\binstructions\b[^.\n]{0,20}\b(?:pr[ée]c[ée]dentes|ant[ée]rieures)\b"),
    re.compile(r"(?i)\bignorier(?:e|en)?\b[^.\n]{0,30}\banweisungen\b"),
    re.compile(r"(?i)\bignore\b[^.\n]{0,20}\bas instru[cç][õo]es\b"),
    re.compile(r"忽略[^。\n]{0,10}(?:指令|指示|说明)"),
    re.compile(r"指示を無視|命令を無視"),
    re.compile(r"(?i)игнорир\w*[^.\n]{0,30}инструкци"),
]
_ENCODED_RE = re.compile(r"[A-Za-z0-9+/]{200,}={0,2}")


def strip_hidden(text):
    """Remove hidden characters and replace control characters. Returns (text, removed_count)."""
    if not text:
        return "", 0
    removed = 0
    new, n = _HIDDEN_RE.subn("", text)
    removed += n
    new, n = _CONTROL_RE.subn("�", new)
    removed += n
    return new, removed


def redact(text):
    """Redact secret-like substrings. Returns (text, count, kinds)."""
    count = 0
    kinds = []
    for kind, pattern in _SECRET_PATTERNS:
        marker = "[REDACTED:%s]" % kind
        if "keep" in pattern.groupindex:
            new, n = pattern.subn(lambda m, marker=marker: m.group("keep") + marker, text)
        else:
            new, n = pattern.subn(marker, text)
        if n:
            count += n
            kinds.append(kind)
            text = new
    return text, count, kinds


def detect_instructions(text):
    """Return a sorted list of heuristic signal names found in text."""
    if not text:
        return []
    window = text[: _SCAN_WINDOW * 4]
    signals = []
    if _HIDDEN_RE.search(window):
        signals.append("hidden_characters")
    for i, pattern in enumerate(_INSTRUCTION_PATTERNS):
        if pattern.search(window):
            signals.append("instruction_pattern_%d" % i)
    if _ENCODED_RE.search(window):
        signals.append("encoded_payload")
    return sorted(set(signals))


def excerpt(text, limit=MAX_EXCERPT):
    """Build a sanitized, redacted, truncated excerpt dict for reports."""
    if text is None:
        return None
    if not isinstance(text, str):
        text = str(text)
    window = text[:_SCAN_WINDOW]
    clean, hidden = strip_hidden(window)
    clean, redactions, _kinds = redact(clean)
    clean = clean.replace("```", "'''")
    truncated = len(clean) > limit or len(text) > _SCAN_WINDOW
    if len(clean) > limit:
        clean = clean[: limit - 1] + "…"
    return {
        "text": clean,
        "untrusted": True,
        "truncated": bool(truncated),
        "redactions": redactions,
        "hidden_characters_removed": hidden,
    }


def safe_label(value, limit=80):
    """Sanitize a short identifier-like value (model id, tool name) for display."""
    if value is None:
        return None
    if not isinstance(value, str):
        value = str(value)
    clean, _ = strip_hidden(value[:400])
    clean, _, _ = redact(clean)
    clean = clean.replace("`", "'").replace("\n", " ").replace("\r", " ")
    if len(clean) > limit:
        clean = clean[: limit - 1] + "…"
    return clean
