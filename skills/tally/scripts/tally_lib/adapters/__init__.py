"""Adapter registry and input loading."""

import os

from ..errors import BlockedError, InputError, UsageError
from ..inputs import check_input_file, display_ref, hash_file, sniff
from . import claude_code, codex, opencode

PROVIDERS = ("auto", "claude-code", "codex", "opencode", "generic")
ADAPTER_VERSIONS = {
    "claude-code": claude_code.ADAPTER_VERSION,
    "codex": codex.ADAPTER_VERSION,
    "opencode": opencode.ADAPTER_VERSION,
}


def detect(path):
    info = sniff(path)
    return info


def _duplicate(ctx, ref, reason):
    ctx.coverage.skipped.append({"ref": ref, "reason": reason, "duplicate": True})
    ctx.coverage.duplicate_inputs += 1
    ctx.warnings.add("duplicate_input", "%s skipped: %s" % (ref, reason))


def load(ctx, paths, provider="auto", session_id=None, include_subagents=True, mapping=None,
         preset=None):
    """Parse every input into ctx.sessions. Refused inputs are recorded, not fatal, unless all fail."""
    loaded = 0
    errors = []
    seen_paths = {}
    seen_hashes = {}
    for raw in paths:
        try:
            real, size = check_input_file(raw, ctx.budget.max_file_bytes)
        except BlockedError as exc:
            ctx.security.add("boundary_refused", str(exc), "refused")
            ctx.coverage.skipped.append({"ref": os.path.basename(raw), "reason": str(exc)})
            errors.append(exc)
            continue
        ref = display_ref(raw)
        canon = os.path.normcase(os.path.realpath(real))
        if canon in seen_paths:
            _duplicate(ctx, ref, "the same file was given more than once (also %s)" % seen_paths[canon])
            continue
        seen_paths[canon] = ref
        digest, _key = hash_file(real, ctx.budget.max_file_bytes)
        if digest is not None and digest in seen_hashes:
            _duplicate(ctx, ref, "identical content to %s" % seen_hashes[digest])
            continue
        if digest is not None:
            seen_hashes[digest] = ref
        kind = provider
        sniffed = None
        if provider == "auto":
            sniffed = sniff(real)
            kind = sniffed.get("provider")
            if kind == "opencode-export":
                kind = "opencode-export"
            elif kind == "otel":
                kind = "generic"
                preset = preset or "otel-genai"
            elif kind is None:
                if mapping or preset:
                    kind = "generic"
                else:
                    exc = InputError("could not detect the trace format of %s; pass --provider or a "
                                     "--mapping file for generic JSON/JSONL" % ref, code="unsupported_format")
                    ctx.coverage.unsupported.append({"ref": ref, "reason": "format not recognized"})
                    errors.append(exc)
                    continue
        elif provider == "opencode":
            head = sniff(real)
            if head.get("format") != "sqlite":
                kind = "opencode-export"
        if ctx.budget.stopped():
            ctx.coverage.skipped.append({"ref": ref, "reason": "budget exhausted before this input"})
            continue
        if kind == "claude-code":
            claude_code.parse(ctx, real, ref, include_subagents=include_subagents)
        elif kind == "codex":
            codex.parse(ctx, real, ref)
        elif kind == "opencode":
            opencode.parse_db(ctx, real, ref, session_id=session_id)
        elif kind == "opencode-export":
            opencode.parse_export(ctx, real, ref, ctx.budget.max_file_bytes)
        elif kind == "generic":
            from . import generic
            generic.parse(ctx, real, ref, mapping=mapping, preset=preset)
        else:
            raise UsageError("unknown provider %r" % kind)
        loaded += 1
    if session_id:
        keep = {k: v for k, v in ctx.sessions.items() if k[1] == session_id}
        if not keep and ctx.sessions:
            raise UsageError("session %r not found in the given inputs" % session_id)
        ctx.sessions = keep or ctx.sessions
    if loaded == 0:
        if errors and all(isinstance(e, BlockedError) for e in errors):
            raise errors[0]
        if errors:
            raise errors[0]
        raise InputError("no usable input")
    for s in ctx.sessions.values():
        s.finalize()
    return loaded
