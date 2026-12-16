"""Install the token-lens skill folder for Claude Code, Codex or OpenCode.

Copies skills/token-lens into the agent's skill directory. Prints the plan and does nothing
without --yes. Refuses to replace an existing, different skill unless --force. Never edits
agent configuration.

Examples:
  python tools/install_skill.py --agent claude-code --scope user --yes
  python tools/install_skill.py --agent codex --scope project --project-dir . --yes
  python tools/install_skill.py --agent all --scope user --yes   (Claude Code and Codex copies;
                                                                 OpenCode reads both locations)
"""

import argparse
import filecmp
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL = os.path.join(ROOT, "skills", "token-lens")
NAME = "token-lens"


def targets(agent, scope, project_dir):
    home = os.path.expanduser("~")
    base = os.path.abspath(project_dir) if scope == "project" else home
    table = {
        "claude-code": os.path.join(base, ".claude", "skills"),
        "codex": os.path.join(base, ".agents", "skills"),
        "opencode": (os.path.join(base, ".opencode", "skills") if scope == "project"
                     else os.path.join(home, ".config", "opencode", "skills")),
    }
    agents = ["claude-code", "codex"] if agent == "all" else [agent]
    return [(a, os.path.join(table[a], NAME)) for a in agents]


def same_tree(a, b):
    cmp = filecmp.dircmp(a, b, ignore=["__pycache__"])
    if cmp.left_only or cmp.right_only or cmp.diff_files or cmp.funny_files:
        return False
    return all(same_tree(os.path.join(a, d), os.path.join(b, d)) for d in cmp.common_dirs)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--agent", required=True, choices=("claude-code", "codex", "opencode", "all"))
    p.add_argument("--scope", required=True, choices=("project", "user"))
    p.add_argument("--project-dir", default=".")
    p.add_argument("--yes", action="store_true", help="perform the copy")
    p.add_argument("--force", action="store_true", help="replace an existing different copy")
    a = p.parse_args()
    plan = targets(a.agent, a.scope, a.project_dir)
    status = 0
    for agent, dest in plan:
        exists = os.path.exists(dest)
        identical = exists and os.path.isdir(dest) and same_tree(SKILL, dest)
        action = "up to date" if identical else ("replace (needs --force)" if exists else "copy")
        if exists and not identical and a.force:
            action = "replace"
        print("%-11s %s -> %s" % (agent, action, dest))
        if not a.yes or identical:
            continue
        if exists and not a.force:
            print("  refused: %s exists and differs; rerun with --force to replace it" % dest)
            status = 1
            continue
        if exists:
            shutil.rmtree(dest)
        shutil.copytree(SKILL, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        print("  installed")
    if not a.yes:
        print("dry run: nothing changed; rerun with --yes to install")
    return status


if __name__ == "__main__":
    sys.exit(main())
