"""Shared adapter state and tool normalization helpers."""

import re
import shlex

from ..fingerprint import internal, normalize_path
from ..model import InputFile, Session, ToolCall
from ..sanitize import detect_instructions, identifier, redact_structure, redact_text
from ..util import canonical_json, json_text_len, stable_id

# Tool kinds: read, search, write, shell, shell_io, web, delegate, coordinate, meta, mcp, other.
# "write" changes known targets; shell, shell_io, mcp and other may change state in unknown ways.
STATE_UNKNOWN_KINDS = {"shell", "shell_io", "mcp", "other"}


class ParseContext:
    def __init__(self, options, budget, coverage, warnings, security, fingerprinter):
        self.options = options
        self.budget = budget
        self.coverage = coverage
        self.warnings = warnings
        self.security = security
        self.fp = fingerprinter
        self.sessions = {}
        self.inputs = []
        self.usage_index = {}
        self._tool_calls = set()
        self._seq = 0
        self.content_samples = 0

    def new_input(self, kind, path, ref, provenance="user-supplied", role="main"):
        inp = InputFile("in-%d" % (len(self.inputs) + 1), kind, path, ref, provenance, role)
        self.inputs.append(inp)
        return inp

    def claim_tool_call(self, provider, call_id):
        """True the first time a tool call id is seen in this run; copies in other inputs are skipped."""
        key = (provider, call_id)
        if key in self._tool_calls:
            return False
        self._tool_calls.add(key)
        return True

    def next_seq(self):
        self._seq += 1
        return self._seq

    def session(self, provider, session_id, adapter_version):
        key = (provider, session_id)
        s = self.sessions.get(key)
        if s is None:
            s = Session(provider, session_id, adapter_version)
            s.usage_index = self.usage_index
            self.sessions[key] = s
        return s

    @property
    def content_analysis(self):
        return bool(self.options.get("content_analysis"))

    @property
    def show_paths(self):
        return bool(self.options.get("show_paths") or self.options.get("content_analysis"))

    def observe_text(self, text, ev_ref, where):
        """In content-analysis mode, flag instruction-like content as a security event."""
        if not self.content_analysis or not text:
            return
        signals = detect_instructions(text)
        if not signals:
            return
        self.security.observe("untrusted_instruction_observed", where, ev_ref, signals)


def stamp(ctx, ev, ts, last_ts_holder):
    """Assign sequence number and effective ordering timestamp to an event."""
    ev.seq = ctx.next_seq()
    if ts is not None:
        ev.order = ts
    else:
        prev = last_ts_holder[0]
        ev.order = prev if prev is not None else float("-inf")


def text_of_blocks(content):
    """Total text and item count of a provider content payload (string or list of blocks)."""
    if content is None:
        return "", 0
    if isinstance(content, str):
        return content, 1
    if isinstance(content, list):
        parts = []
        items = 0
        for block in content:
            items += 1
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                t = block.get("text")
                if isinstance(t, str):
                    parts.append(t)
                elif isinstance(block.get("content"), (str, list)):
                    sub, _ = text_of_blocks(block.get("content"))
                    parts.append(sub)
        return "\n".join(parts), items
    if isinstance(content, dict):
        t = content.get("text") or content.get("output") or content.get("content")
        if isinstance(t, (str, list)):
            return text_of_blocks(t)
        return canonical_json(content), 1
    return str(content), 1


def apply_result(ctx, tc, text, items, is_error, ts, input_id, loc):
    tc.has_result = True
    tc.result_chars = len(text)
    tc.result_items = items
    tc.result_digest = internal("tool-result", text)
    tc.is_error = is_error
    tc.result_ts = ts
    tc.result_input_id = input_id
    tc.result_loc = loc
    if ctx.content_analysis and is_error:
        tc.error_sample = redact_text(text[:16384])[:4096]


def set_target(ctx, tc, path):
    if not isinstance(path, str) or not path:
        return
    norm = normalize_path(path)
    tc.target_digest = internal("path", norm)
    if ctx.show_paths:
        tc.target_display = norm[-160:]


def set_input(ctx, tc, input_obj):
    tc.input_chars = json_text_len(input_obj)
    if isinstance(input_obj, str):
        tc.input_digest = internal("tool-input:" + tc.name, input_obj)
    else:
        try:
            tc.input_digest = internal("tool-input:" + tc.name, canonical_json(input_obj))
        except (TypeError, ValueError):
            tc.input_digest = internal("tool-input:" + tc.name, repr(input_obj))
    if ctx.content_analysis:
        # Redact by key name and value shape before serializing, so nested secrets never reach an
        # excerpt in escaped JSON form.
        if isinstance(input_obj, str):
            sample = redact_text(input_obj[:65536])
        else:
            sample = canonical_json(redact_structure(input_obj))
        tc.text_sample = sample[:4096]


def set_delegation(ctx, tc, prompt, subagent_type=None):
    if isinstance(prompt, str):
        tc.prompt_chars = len(prompt)
        tc.prompt_digest = internal("delegation-prompt", prompt.strip())
        if ctx.content_analysis:
            tc.text_sample = redact_text(prompt[:65536])[:4096]
    if isinstance(subagent_type, str):
        tc.subagent_type = clean(subagent_type, 80)


def clean(value, limit=120):
    """Identifier-like strings from traces (model, session, agent ids): sanitized and redacted."""
    if not isinstance(value, str) or not value:
        return None
    return identifier(value, limit) or None


def new_tool(name, call_id, kind):
    """Tool names come from untrusted traces: strip hidden characters, redact, cap length."""
    name = identifier(name, 120) if isinstance(name, str) and name else "unknown"
    call_id = call_id[:200] if isinstance(call_id, str) and call_id else None
    return ToolCall(call_id, name or "unknown", kind)


# ------------------------------------------------------------ shell parsing

_PATCH_FILE_RE = re.compile(r"^\*\*\* (?:Update|Add|Delete) File: (.+)$|^\*\*\* Move to: (.+)$", re.M)
_SED_RANGE_RE = re.compile(r"^(\d+)(?:,(\d+))?p$")


def patch_targets(text):
    if not isinstance(text, str):
        return []
    out = []
    for m in _PATCH_FILE_RE.finditer(text[:2000000]):
        path = (m.group(1) or m.group(2) or "").strip()
        if path:
            out.append(path)
    return out


def parse_shell_read(command):
    """Recognize a simple single file-read command. Returns (path, range_key, full) or None.

    Only plain commands without pipes, redirection or chaining are recognized;
    everything else stays a generic shell call.
    """
    if isinstance(command, list):
        argv = [a for a in command if isinstance(a, str)]
        if len(argv) >= 3 and argv[0] in ("bash", "sh", "zsh", "pwsh", "powershell") and argv[1] in ("-lc", "-c", "-Command"):
            return parse_shell_read(argv[2])
    elif isinstance(command, str):
        if len(command) > 2000 or any(ch in command for ch in "|;&><`$\n"):
            return None
        try:
            argv = shlex.split(command, posix=True)
        except ValueError:
            return None
    else:
        return None
    if not argv:
        return None
    prog = argv[0].lower()
    args = argv[1:]
    if prog in ("cat", "type", "nl") and len(args) >= 1:
        files = [a for a in args if not a.startswith("-")]
        if len(files) == 1:
            return files[0], None, True
    if prog == "sed" and len(args) == 3 and args[0] == "-n":
        m = _SED_RANGE_RE.match(args[1])
        if m:
            return args[2], "lines:%s-%s" % (m.group(1), m.group(2) or m.group(1)), False
    if prog in ("head", "tail"):
        files = [a for a in args if not a.startswith("-") and not a.isdigit()]
        if len(files) == 1:
            return files[0], "%s:%s" % (prog, " ".join(a for a in args if a != files[0])), False
    if prog in ("get-content", "gc"):
        files = [a for a in args if not a.startswith("-") and not a.isdigit()]
        if len(files) == 1:
            opts = " ".join(a for a in args if a != files[0])
            return files[0], ("ps:" + opts) if opts else None, not opts
    return None


def classify_shell_search(command):
    if isinstance(command, list):
        command = " ".join(a for a in command if isinstance(a, str))
    if not isinstance(command, str):
        return False
    head = command.strip().split(" ", 1)[0].lower() if command.strip() else ""
    return head in ("rg", "grep", "find", "fd", "ls", "dir", "get-childitem", "select-string") and \
        not any(ch in command for ch in ";&>|")


def session_key_id(provider, path, fallback):
    return fallback or stable_id("sess-", provider, path)
