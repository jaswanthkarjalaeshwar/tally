"""AST security lint for the shipped skill code.

Forbids: eval/exec/compile, os.system/os.popen, subprocess (TokenLens runs no subprocesses),
pickle/marshal, non-literal __import__/import_module, network modules, sqlite3 outside the
OpenCode adapter, and file writes outside output.py.
Usage: python tools/security_lint.py
"""

import ast
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL_SCRIPTS = os.path.join(ROOT, "skills", "token-lens", "scripts")
NETWORK = {"socket", "ssl", "urllib", "http", "ftplib", "smtplib", "telnetlib", "xmlrpc", "asyncio"}
BANNED_MODULES = {"subprocess", "pickle", "marshal", "shelve", "ctypes", "multiprocessing"} | NETWORK
WRITE_MODES = ("w", "a", "x", "+")


def lint_file(path):
    rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), filename=rel)
    problems = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            for n in names:
                top = n.split(".")[0]
                if top in BANNED_MODULES:
                    problems.append("%s:%d imports %s" % (rel, node.lineno, n))
                if top == "sqlite3" and not rel.endswith(("adapters/opencode.py", "report.py")):
                    problems.append("%s:%d imports sqlite3 outside the OpenCode adapter" % (rel, node.lineno))
        if isinstance(node, ast.Call):
            f = node.func
            name = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else None)
            owner = f.value.id if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) else None
            if name in ("eval", "exec", "compile") and owner in (None, "builtins"):
                problems.append("%s:%d calls %s" % (rel, node.lineno, name))
            if owner == "os" and name in ("system", "popen", "execv", "execve", "spawnv", "startfile"):
                problems.append("%s:%d calls os.%s" % (rel, node.lineno, name))
            if name in ("__import__", "import_module") and not (node.args and isinstance(node.args[0], ast.Constant)):
                problems.append("%s:%d dynamic import" % (rel, node.lineno))
            for kw in node.keywords:
                if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                    problems.append("%s:%d shell=True" % (rel, node.lineno))
            if name in ("open", "fdopen") and not rel.endswith("token_lens_lib/output.py"):
                mode = None
                if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                    mode = node.args[1].value
                for kw in node.keywords:
                    if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                        mode = kw.value.value
                if isinstance(mode, str) and any(c in mode for c in WRITE_MODES):
                    problems.append("%s:%d opens a file for writing outside output.py" % (rel, node.lineno))
    return problems


def main():
    problems = []
    for root, dirs, files in os.walk(SKILL_SCRIPTS):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for n in sorted(files):
            if n.endswith(".py"):
                problems.extend(lint_file(os.path.join(root, n)))
    for p in problems:
        print("error: " + p)
    print("security lint: %s" % ("clean" if not problems else "%d problem(s)" % len(problems)))
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
