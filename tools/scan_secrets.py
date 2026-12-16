"""Fail if the repository contains secret-like literals. Test fixtures build such strings at runtime.

Usage: python tools/scan_secrets.py
"""

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATTERNS = [
    ("anthropic-key", re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}")),
    ("openai-key", re.compile(r"sk-(?:proj-)?[A-Za-z0-9]{32,}")),
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    ("github-token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}\b")),
    ("github-pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}\b")),
    ("slack-token", re.compile(r"\bxox[abposr]-[0-9]{6,}-[A-Za-z0-9\-]{10,}")),
    ("stripe-live", re.compile(r"\b(?:sk|rk)_live_[A-Za-z0-9]{20,}")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
]
SKIP_DIRS = {".git", "__pycache__", "dist", "build", ".venv"}
TEXT_EXT = {".py", ".md", ".json", ".jsonl", ".txt", ".yml", ".yaml", ".toml", ".cfg", ".ini", ""}


def main():
    hits = []
    for root, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for n in files:
            if os.path.splitext(n)[1].lower() not in TEXT_EXT:
                continue
            path = os.path.join(root, n)
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
            except OSError:
                continue
            for kind, rx in PATTERNS:
                for m in rx.finditer(text):
                    line = text.count("\n", 0, m.start()) + 1
                    hits.append("%s:%d %s" % (os.path.relpath(path, ROOT).replace(os.sep, "/"), line, kind))
    for h in hits:
        print("error: secret-like literal at " + h)
    print("secret scan: %s" % ("clean" if not hits else "%d hit(s)" % len(hits)))
    return 0 if not hits else 1


if __name__ == "__main__":
    sys.exit(main())
