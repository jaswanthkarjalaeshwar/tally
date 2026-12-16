"""Validate skills/token-lens against the Agent Skills specification (the same checks as its reference
validator, skills-ref) plus repository hygiene.

Usage: python tools/validate_skill.py [skill_dir]
Exit 0 when valid; prints errors and warnings otherwise.
"""

import os
import re
import sys
import unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALLOWED = {"name", "description", "license", "allowed-tools", "metadata", "compatibility"}
PORTABLE = {"name", "description", "license", "metadata", "compatibility"}
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


def parse_frontmatter(text):
    if not text.startswith("---\n"):
        raise ValueError("SKILL.md must start with a '---' frontmatter block")
    end = text.find("\n---\n", 4)
    if end < 0:
        raise ValueError("frontmatter is not closed")
    block = text[4:end]
    body = text[end + 5:]
    data = {}
    current = None
    for raw in block.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if raw.startswith("  ") and current is not None:
            k, _, v = raw.strip().partition(":")
            if not isinstance(data[current], dict):
                raise ValueError("unexpected indentation under %s" % current)
            data[current][k.strip()] = _scalar(v.strip())
            continue
        k, sep, v = raw.partition(":")
        if not sep:
            raise ValueError("cannot parse frontmatter line: %r" % raw)
        k = k.strip()
        v = v.strip()
        if v.startswith(("[", "{", "&", "*", "!", "|", ">")):
            raise ValueError("use plain block style for %s (no flow, anchors, tags or block scalars)" % k)
        if v == "":
            data[k] = {}
            current = k
        else:
            data[k] = _scalar(v)
            current = None
    return data, body


def _scalar(v):
    if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
        return v[1:-1].replace('\\"', '"')
    return v


def validate(skill_dir):
    errors, warnings = [], []
    path = os.path.join(skill_dir, "SKILL.md")
    if not os.path.isfile(path):
        return ["Missing required file: SKILL.md"], warnings
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    try:
        fm, body = parse_frontmatter(text)
    except ValueError as exc:
        return [str(exc)], warnings
    extra = set(fm) - ALLOWED
    if extra:
        errors.append("Unexpected fields in frontmatter: %s" % sorted(extra))
    if set(fm) - PORTABLE:
        warnings.append("non-portable frontmatter keys: %s" % sorted(set(fm) - PORTABLE))
    name = fm.get("name")
    if not isinstance(name, str) or not name.strip():
        errors.append("Field 'name' must be a non-empty string")
    else:
        name = unicodedata.normalize("NFKC", name.strip())
        if len(name) > 64:
            errors.append("name exceeds 64 characters")
        if not NAME_RE.match(name):
            errors.append("name must match ^[a-z0-9]+(-[a-z0-9]+)*$ (ASCII)")
        if unicodedata.normalize("NFKC", os.path.basename(os.path.abspath(skill_dir))) != name:
            errors.append("Directory name must match skill name %r" % name)
    desc = fm.get("description")
    if not isinstance(desc, str) or not desc.strip():
        errors.append("Field 'description' must be a non-empty string")
    elif len(desc) > 1024:
        errors.append("Description exceeds 1024 characters (%d)" % len(desc))
    else:
        head = desc[:250].lower()
        if "use when" not in desc.lower():
            warnings.append("description should say when to use the skill")
        if "do not use" not in desc.lower():
            warnings.append("description should include negative cases")
        if "token" not in head:
            warnings.append("trigger words should appear in the first 250 characters")
    comp = fm.get("compatibility")
    if comp is not None and (not isinstance(comp, str) or len(comp) > 500):
        errors.append("compatibility must be a string of at most 500 characters")
    if fm.get("license") != "MIT":
        errors.append("license must be MIT")
    meta = fm.get("metadata")
    if meta is not None and (not isinstance(meta, dict) or not all(isinstance(v, str) for v in meta.values())):
        errors.append("metadata must be a string-to-string map")
    lines = body.count("\n")
    if lines > 500:
        errors.append("SKILL.md body over 500 lines")
    elif lines > 200:
        warnings.append("SKILL.md body over 200 lines (%d)" % lines)
    words = len(body.split())
    if words > 2200:
        warnings.append("SKILL.md body is about %d words; target is about 2,000 tokens" % words)
    for ref in sorted(set(re.findall(r"`((?:scripts|references|assets)/[^`\s]+)`", body))):
        if not os.path.exists(os.path.join(skill_dir, ref)):
            errors.append("referenced path does not exist: %s" % ref)
    for bad in ("${CLAUDE_SKILL_DIR}", "$ARGUMENTS"):
        if bad in body:
            errors.append("non-portable placeholder in body: %s" % bad)
    for root, dirs, files in os.walk(skill_dir):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for d in dirs:
            if d in ("tests", "fixtures", "evals"):
                errors.append("tests, fixtures and evals must not ship inside the skill: %s" % d)
    if not os.path.isfile(os.path.join(skill_dir, "LICENSE.txt")):
        errors.append("skill must include LICENSE.txt")
    repo = os.path.dirname(os.path.dirname(os.path.abspath(skill_dir)))
    for forbidden in (".claude", "CLAUDE.md", "AGENTS.md"):
        if os.path.exists(os.path.join(repo, forbidden)):
            errors.append("repository must not contain %s" % forbidden)
    return errors, warnings


def main(argv):
    skill_dir = argv[1] if len(argv) > 1 else os.path.join(ROOT, "skills", "token-lens")
    errors, warnings = validate(skill_dir)
    for w in warnings:
        print("warning: " + w)
    for e in errors:
        print("error: " + e)
    print("valid" if not errors else "invalid")
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
