"""Sanitization, secret redaction and instruction-like content detection.

Everything read from a trace is untrusted data. These helpers make excerpts
safe to display: hidden and control characters are removed, secret-like
strings are redacted and text is truncated. Instruction detection is a
heuristic that only labels content; TokenLens has no capability to act on
trace content, which is the real control.
"""

import functools
import hashlib
import json
import math
import os
import re

MAX_EXCERPT = 240
_SCAN_WINDOW = 4096

# Bidi controls, zero-width characters, word joiner, BOM, tag characters.
_HIDDEN_RE = re.compile(
    "[‪-‮⁦-⁩​-‍⁠﻿\U000e0000-\U000e007f]"
)
# C0 controls except tab and newline, DEL and C1 controls.
_CONTROL_RE = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f]")

# Secret redaction is best effort and works in two layers:
# 1. Structured values (tool inputs) are redacted by key name before they are serialized
#    (redact_structure), so nested secrets never reach an excerpt in escaped form.
# 2. Every remaining string is scanned for value shapes (redact): known token prefixes, also when
#    glued to other text; key-value assignments whose key ends in a secret word, in plain,
#    quoted, escaped-JSON, "=>" and connection-string form; XML elements; secret flags;
#    curl -u, sshpass -p and mysql -p; Basic and Bearer authorization; URL credentials.
# Patterns with a "keep" group preserve the key or flag and replace only the value.
_KW = (r"pass(?:word|wd|phrase)?(?![A-Za-z])|passwd|passphrase|pwd|secret|api[_\-]?key|access[_\-]?key|"
       r"private[_\-]?key|client[_\-]?secret|credentials?|account[_\-]?key|shared[_\-]?access[_\-]?key|"
       r"connection[_\-]?string|authorization|auth(?![A-Za-z])|session[_\-]?key|signing[_\-]?key")
_KEY = r"(?<![A-Za-z0-9])[A-Za-z0-9_.\-]*?(?:%s)[A-Za-z0-9_\-]*" % _KW
_TOKEN_KEY = r"(?<![A-Za-z0-9])[A-Za-z0-9_.\-]*?tokens?[A-Za-z0-9_\-]*"
_QUOTE = r"(?:\\?[\"'])?"
_SEP = r"\s*(?:=>|[:=])\s*"
_VAL = (r"(?:\\\"(?:(?!\\\").){4,400}?\\\""
        r"|\"(?:[^\"\\\n]|\\.){4,400}?\""
        r"|'(?:[^'\\\n]|\\.){4,400}?'"
        r"|[^\s'\"\\,;<>]{4,})")
_LETTER_AHEAD = r"(?=(?:\\?[\"'])?[^\s'\"\\]*[A-Za-z])"
_FLAG_KW = (r"pass(?:word|wd|phrase)?|pwd|secret|api-?key|access-?key|private-?key|credentials?|"
            r"account-?key|auth")
_SECRET_PATTERNS = [(kind, re.compile(rx)) for kind, rx in (
    ("pem-private-key", r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)"),
    ("anthropic-key", r"sk-ant-[A-Za-z0-9_\-]{8,}"),
    ("openai-key", r"sk-(?:proj|svcacct|admin)-[A-Za-z0-9_\-]{16,}"),
    ("openai-key", r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_\-]{20,}"),
    ("aws-access-key", r"(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])"),
    ("github-token", r"(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"),
    ("github-pat", r"github_pat_[A-Za-z0-9_]{20,}"),
    ("slack-token", r"xox[abposr]-[A-Za-z0-9\-]{10,}"),
    ("stripe-key", r"(?:sk|rk)_live_[A-Za-z0-9]{10,}"),
    ("google-api-key", r"AIza[0-9A-Za-z_\-]{30,}"),
    ("npm-token", r"npm_[A-Za-z0-9]{36}"),
    ("gitlab-token", r"gl(?:pat|dt|rt|ptt|cbt|imt|oas)-[A-Za-z0-9_\-]{20,}"),
    ("huggingface-token", r"hf_[A-Za-z0-9]{30,}"),
    ("sendgrid-key", r"SG\.[A-Za-z0-9_\-]{16,}\.[A-Za-z0-9_\-]{16,}"),
    ("pypi-token", r"pypi-AgE[A-Za-z0-9_\-]{50,}"),
    ("shopify-token", r"shp(?:at|ss|ca|pa)_[a-fA-F0-9]{32}"),
    ("digitalocean-token", r"do[por]_v1_[a-f0-9]{64}"),
    ("jwt", r"eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),
    ("bearer-token", r"(?i)(?P<keep>\bbearer\s+)[A-Za-z0-9_\-\.=+/]{12,}"),
    ("basic-auth", r"(?i)(?P<keep>\bbasic\s+)(?:[A-Za-z0-9+/]{8,}={1,2}|[A-Za-z0-9+/]{16,})(?![A-Za-z0-9+/=])"),
    ("url-credentials", r"(?i)(?P<keep>\b[a-z][a-z0-9+.\-]*://[^/\s:@]+:)[^/\s@]+(?=@)"),
    ("curl-user", r"(?P<keep>(?<![A-Za-z0-9\-])(?:-u|--user)(?:\s+|=)['\"]?[^\s:'\"@/]+:)[^\s'\"]+"),
    ("sshpass", r"(?P<keep>\bsshpass\b[^\n]{0,100}?\s-p\s*)['\"]?[^\s'\"]+"),
    ("mysql-password", r"(?P<keep>\b(?:mysql|mysqldump|mysqladmin|mariadb|mariadb-dump)\b[^\n]{0,200}?\s-p)[^\s'\"]{4,}"),
    ("password-flag", r"(?i)(?P<keep>(?<![A-Za-z0-9])--?[A-Za-z0-9_\-]*?(?:" + _FLAG_KW + r")[A-Za-z0-9_\-]*(?:\s+|=))" + _VAL),
    ("token-flag", r"(?i)(?P<keep>(?<![A-Za-z0-9])--?[A-Za-z0-9_\-]*?tokens?[A-Za-z0-9_\-]*(?:\s+|=))" + _LETTER_AHEAD + _VAL),
    ("xml-secret", r"(?i)(?P<keep><(?P<tag>(?=[A-Za-z_])[\w:.\-]*?(?:password|passwd|pwd|secret|token|apikey|api_key|accesskey|"
                   r"access_key|privatekey|private_key|credential|accountkey)[\w:.\-]*)(?:\s[^<>]*)?>)[^<]+?(?=</(?P=tag)\s*>)"),
    ("netrc-password", r"(?i)(?P<keep>\b(?:machine|default|login)\b[^\n]{0,200}?\s(?:password|passwd)\s+)[^\s'\"]{4,}"),
    ("name-value-secret", r"(?i)(?P<keep>" + _QUOTE + r"(?:name|key)" + _QUOTE + _SEP + _QUOTE + _KEY + _QUOTE +
                          r"\s*[,\r\n]+\s*-?\s*" + _QUOTE + r"(?:value|val)" + _QUOTE + _SEP + r")" + _VAL),
    ("secret-assignment", r"(?i)(?P<keep>" + _KEY + _QUOTE + _SEP + r")" + _VAL),
    ("token-assignment", r"(?i)(?P<keep>" + _TOKEN_KEY + _QUOTE + _SEP + r")" + _LETTER_AHEAD + _VAL),
)]

_SENSITIVE_WORDS = ("password", "passwd", "passphrase", "secret", "apikey", "accesskey", "privatekey",
                    "clientsecret", "authorization", "cookie", "credential", "accountkey", "sharedaccesskey",
                    "connectionstring", "sessionkey", "signingkey", "encryptionkey", "bearer", "apitoken")
_SENSITIVE_EXACT = {"pwd", "pass", "auth", "token", "sig", "signature", "key"}
_AUTH_PART = re.compile(r"(?:^|[_\-.\s])(?:auth|pwd|pass)(?:$|[_\-.\s])", re.I)
_MAX_NODES = 20000


def sensitive_key(key):
    """'strong' for secret-bearing key names, 'token' for token-named keys, else None."""
    if not isinstance(key, str):
        return None
    norm = re.sub(r"[\s_\-.]", "", key.lower())
    if any(w in norm for w in _SENSITIVE_WORDS) or norm in _SENSITIVE_EXACT or _AUTH_PART.search(key):
        return "token" if norm == "token" else "strong"
    if "token" in norm:
        return "token"
    return None


_FLAG_RE = re.compile(r"(?i)^--?[A-Za-z0-9_\-]*?(?:" + _FLAG_KW + r"|tokens?)[A-Za-z0-9_\-]*$")
_PASSWORD_P_PROGRAMS = {"mysql", "mysqldump", "mysqladmin", "mariadb", "mariadb-dump", "sshpass"}


def _secret_flag(value, prog):
    """True when an argv element is a flag whose value is the next element and may be secret."""
    if not isinstance(value, str):
        return False
    if value == "-p" and prog in _PASSWORD_P_PROGRAMS:
        return True
    if value in ("-u", "--user") and prog in ("curl", "wget"):
        return True
    if _FLAG_RE.match(value):
        return "tokens" not in value.lower()  # plural "tokens" flags take counts, not secrets
    return False


def redact_structure(obj, _depth=0, _budget=None):
    """Redact a JSON-like value: secret-named keys lose their values, string leaves are scanned.

    Token-named keys keep numeric values (token counts are not secrets). Strings that hold JSON
    are parsed, redacted structurally and re-serialized.
    """
    if _budget is None:
        _budget = [_MAX_NODES]
    _budget[0] -= 1
    if _budget[0] < 0 or _depth > 40:
        return "[TRUNCATED]"
    if isinstance(obj, dict):
        out = {}
        named = None
        for nk in ("name", "Name", "key", "Key", "NAME", "KEY"):
            if isinstance(obj.get(nk), str) and sensitive_key(obj[nk]):
                named = sensitive_key(obj[nk])
                break
        for k, v in obj.items():
            if named and k in ("value", "Value", "val", "Val", "VALUE") and v is not None and not isinstance(v, bool) \
                    and not (named == "token" and isinstance(v, (int, float))):
                out[k] = "[REDACTED]"
                continue
            kind = sensitive_key(k)
            if kind and v is not None and not isinstance(v, bool):
                if kind == "token" and isinstance(v, (int, float)):
                    out[k] = v
                else:
                    out[k] = "[REDACTED]"
            else:
                out[k] = redact_structure(v, _depth + 1, _budget)
        return out
    if isinstance(obj, list):
        out = []
        redact_next = False
        prog = os.path.basename(obj[0]).lower() if obj and isinstance(obj[0], str) else ""
        for v in obj:
            if redact_next and isinstance(v, str):
                out.append("[REDACTED]")
                redact_next = False
                continue
            redact_next = _secret_flag(v, prog)
            out.append(redact_structure(v, _depth + 1, _budget))
        return out
    if isinstance(obj, str):
        return redact_text(obj, _depth, _budget)
    return obj


def redact_text(text, _depth=0, _budget=None):
    stripped = text.strip()
    if stripped[:1] in ("{", "[") and len(stripped) <= 1024 * 1024:
        try:
            parsed = json.loads(stripped)
        except ValueError:
            parsed = None
        if isinstance(parsed, (dict, list)):
            return json.dumps(redact_structure(parsed, _depth + 1, _budget), ensure_ascii=False,
                              separators=(",", ":"))
    return redact(text)[0]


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


_RUN_RE = re.compile(r"[A-Za-z0-9+/=]{32,}")


def _high_entropy(run):
    if not (any(c.isdigit() for c in run) and any(c.isalpha() for c in run)):
        return False
    counts = {}
    for c in run:
        counts[c] = counts.get(c, 0) + 1
    n = float(len(run))
    entropy = -sum((v / n) * math.log(v / n, 2) for v in counts.values())
    return entropy >= 3.5


@functools.lru_cache(maxsize=8192)
def identifier(value, limit=120):
    """Report-safe identifier (model, session, agent or tool name).

    Hidden characters are removed. If the value contains anything secret-like (a known key prefix,
    an assignment, or a long high-entropy run), a short hash is printed instead of the text.
    """
    if not isinstance(value, str) or not value:
        return None
    stripped, _ = strip_hidden(value[:2000])
    _red, n, _kinds = redact(stripped)
    if n or any(_high_entropy(r) for r in _RUN_RE.findall(stripped)):
        return "hash:" + hashlib.sha256(stripped.encode("utf-8", "replace")).hexdigest()[:12]
    return safe_label(stripped, limit)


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
