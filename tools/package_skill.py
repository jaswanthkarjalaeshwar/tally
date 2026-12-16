"""Build a deterministic zip of skills/token-lens and print its sha256.

Entries are stored uncompressed so the archive bytes do not depend on the zlib build of the
interpreter (deflate output differs between Python builds).

Usage: python tools/package_skill.py [--out dist/token-lens.zip] [--check]
--check builds twice into a temporary directory and fails if the hashes differ.
"""

import argparse
import hashlib
import os
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL = os.path.join(ROOT, "skills", "token-lens")
FIXED = (1980, 1, 1, 0, 0, 0)


def files(skill_dir):
    out = []
    for root, dirs, names in os.walk(skill_dir):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for n in sorted(names):
            if n.endswith((".pyc", ".pyo")) or n == ".DS_Store":
                continue
            full = os.path.join(root, n)
            rel = os.path.relpath(full, os.path.dirname(skill_dir)).replace(os.sep, "/")
            out.append((rel, full))
    return sorted(out)


def build(out_path, skill_dir=SKILL):
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_STORED) as zf:
        for rel, full in files(skill_dir):
            info = zipfile.ZipInfo(rel, date_time=FIXED)
            info.compress_type = zipfile.ZIP_STORED
            info.external_attr = (0o644 & 0xFFFF) << 16
            with open(full, "rb") as fh:
                data = fh.read().replace(b"\r\n", b"\n") if rel.endswith((".py", ".md", ".json", ".txt")) else fh.read()
            zf.writestr(info, data)
    with open(out_path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", default=os.path.join(ROOT, "dist", "token-lens.zip"))
    p.add_argument("--check", action="store_true")
    a = p.parse_args()
    if a.check:
        tmp = tempfile.mkdtemp(prefix="tl-pkg-")
        h1 = build(os.path.join(tmp, "a.zip"))
        h2 = build(os.path.join(tmp, "b.zip"))
        print("build 1 sha256 %s\nbuild 2 sha256 %s" % (h1, h2))
        if h1 != h2:
            print("error: builds differ")
            return 1
        print("reproducible")
        return 0
    digest = build(a.out)
    print("%s  %s" % (digest, os.path.relpath(a.out, ROOT)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
