"""Check that shipped code imports only the standard library and parses as Python 3.10.

Usage: python tools/check_stdlib_only.py   (needs Python 3.10+ for sys.stdlib_module_names)
"""

import ast
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL_SCRIPTS = os.path.join(ROOT, "skills", "token-lens", "scripts")
LOCAL = {"token_lens_lib"}


def main():
    std = set(sys.stdlib_module_names)
    problems = []
    for root, dirs, files in os.walk(SKILL_SCRIPTS):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for n in sorted(files):
            if not n.endswith(".py"):
                continue
            path = os.path.join(root, n)
            rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
            with open(path, encoding="utf-8") as fh:
                src = fh.read()
            try:
                tree = ast.parse(src, filename=rel, feature_version=(3, 10))
            except SyntaxError as exc:
                problems.append("%s: does not parse as Python 3.10: %s" % (rel, exc))
                continue
            for node in ast.walk(tree):
                mods = []
                if isinstance(node, ast.Import):
                    mods = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    mods = [node.module or ""]
                for m in mods:
                    top = m.split(".")[0]
                    if top not in std and top not in LOCAL:
                        problems.append("%s:%d non-stdlib import %s" % (rel, node.lineno, m))
    for p in problems:
        print("error: " + p)
    print("stdlib-only check: %s" % ("clean" if not problems else "%d problem(s)" % len(problems)))
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
