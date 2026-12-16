"""Command line interface."""

import argparse
import os
import sys
import traceback

from . import __version__
from .errors import EXIT_BLOCKED, EXIT_FAILED, EXIT_GATE, EXIT_OK, EXIT_USAGE, TokenLensError, UsageError
from .output import to_json, write_atomic
from .render import render_analyze, render_generic
from .report import capabilities, envelope
from .util import now_ts

SEVERITY_ORDER = ["info", "low", "medium", "high", "critical"]


def _output_opts(p):
    g = p.add_argument_group("output")
    g.add_argument("--format", choices=("markdown", "json"), default="markdown", help="stdout format (default markdown)")
    g.add_argument("--json-out", metavar="PATH", help="also write the JSON report to PATH (atomic)")
    g.add_argument("--md-out", metavar="PATH", help="also write the Markdown report to PATH (atomic)")
    g.add_argument("--overwrite", action="store_true", help="allow replacing existing output files")
    g.add_argument("--detail", choices=("summary", "full"), default="summary", help="Markdown detail level")
    g.add_argument("--deterministic", action="store_true",
                   help="fixed timestamps (SOURCE_DATE_EPOCH or 0), input-derived run id and salt")
    g.add_argument("--debug", action="store_true", help="show tracebacks on internal errors")


def _analysis_opts(p, multi=True):
    p.add_argument("--provider", default="auto", choices=("auto", "claude-code", "codex", "opencode", "generic"))
    p.add_argument("--session", metavar="ID", help="session id (required for OpenCode databases)")
    p.add_argument("--pricing", action="append", metavar="FILE", help="price table JSON (repeatable); default: bundled tables")
    p.add_argument("--no-pricing", action="store_true", help="skip cost estimation")
    p.add_argument("--content-analysis", action="store_true",
                   help="allow sanitized, redacted, truncated excerpts and content heuristics (default: metadata only)")
    p.add_argument("--show-paths", action="store_true", help="show sanitized file paths of tool targets (implied by --content-analysis)")
    p.add_argument("--idle-gap", type=float, default=300.0, metavar="SECONDS", help="gaps longer than this are idle (default 300)")
    p.add_argument("--outcomes", metavar="FILE", help="outcome ledger JSON (for example a Proof ledger); untrusted")
    p.add_argument("--fingerprint-salt", metavar="SALT", help="fixed fingerprint salt for comparable fingerprints across runs")
    p.add_argument("--no-subagents", action="store_true", help="do not read linked Claude Code subagent files")
    p.add_argument("--mapping", metavar="FILE", help="field mapping for generic JSON/JSONL input")
    p.add_argument("--preset", choices=("otel-genai",), help="built-in generic mapping (experimental)")
    b = p.add_argument_group("budgets")
    b.add_argument("--max-events", type=int, default=1000000,
                   help="records to read before stopping with a partial report (memory is about 1.5 KB per event)")
    b.add_argument("--max-file-bytes", type=int, default=4 * 1024 ** 3)
    b.add_argument("--max-total-bytes", type=int, default=16 * 1024 ** 3)
    b.add_argument("--max-line-bytes", type=int, default=64 * 1024 ** 2)
    b.add_argument("--max-files", type=int, default=1000)
    b.add_argument("--timeout", type=float, default=900.0, metavar="SECONDS")
    t = p.add_argument_group("thresholds")
    t.add_argument("--oversized-chars", type=int, default=50000)
    t.add_argument("--large-read-chars", type=int, default=20000)
    t.add_argument("--large-handoff-chars", type=int, default=20000)


def build_parser():
    p = argparse.ArgumentParser(prog="token_lens.py", description="TokenLens: where agent sessions spend tokens, "
                                "time and money, with evidence-backed inefficiency findings. Local and offline.")
    p.add_argument("--version", action="version", version="token-lens %s" % __version__)
    sub = p.add_subparsers(dest="command", metavar="command")
    sp = sub.add_parser("capabilities", help="report runtime capabilities and execution mode (JSON)")
    _output_opts(sp)
    sp = sub.add_parser("detect", help="detect the trace format of a file (reads a bounded prefix)")
    sp.add_argument("path")
    _output_opts(sp)
    sp = sub.add_parser("analyze", help="analyze one or more session traces")
    sp.add_argument("paths", nargs="+", metavar="PATH")
    _analysis_opts(sp)
    sp.add_argument("--fail-on", choices=SEVERITY_ORDER, help="exit 1 if any finding has this severity or higher")
    _output_opts(sp)
    sp = sub.add_parser("pricing", help="show or validate price tables")
    sp.add_argument("action", choices=("show", "validate"))
    sp.add_argument("file", nargs="?", help="price table JSON (validate requires it; show defaults to bundled)")
    _output_opts(sp)
    _register_p1(sub)
    return p


def _register_p1(sub):
    try:
        from . import extra_commands
    except ImportError:
        return
    extra_commands.register(sub, _output_opts, _analysis_opts)


def _opts_from(args):
    return {
        "command": args.command,
        "paths": getattr(args, "paths", None),
        "provider": getattr(args, "provider", "auto"),
        "session": getattr(args, "session", None),
        "pricing": getattr(args, "pricing", None),
        "no_pricing": getattr(args, "no_pricing", False),
        "content_analysis": getattr(args, "content_analysis", False),
        "show_paths": getattr(args, "show_paths", False),
        "idle_gap": getattr(args, "idle_gap", 300.0),
        "outcomes": getattr(args, "outcomes", None),
        "fingerprint_salt": getattr(args, "fingerprint_salt", None),
        "no_subagents": getattr(args, "no_subagents", False),
        "mapping": getattr(args, "mapping", None),
        "preset": getattr(args, "preset", None),
        "deterministic": getattr(args, "deterministic", False),
        "max_events": getattr(args, "max_events", None),
        "max_file_bytes": getattr(args, "max_file_bytes", None),
        "max_total_bytes": getattr(args, "max_total_bytes", None),
        "max_line_bytes": getattr(args, "max_line_bytes", None),
        "max_files": getattr(args, "max_files", None),
        "timeout": getattr(args, "timeout", None),
        "thresholds": {
            "oversized_result_chars": getattr(args, "oversized_chars", 50000),
            "large_read_chars": getattr(args, "large_read_chars", 20000),
            "large_handoff_chars": getattr(args, "large_handoff_chars", 20000),
        },
    }


def _validate_numbers(opts):
    for key in ("max_events", "max_file_bytes", "max_total_bytes", "max_line_bytes", "max_files"):
        v = opts.get(key)
        if v is not None and v <= 0:
            raise UsageError("--%s must be positive" % key.replace("_", "-"))
    if opts.get("idle_gap") is not None and opts["idle_gap"] <= 0:
        raise UsageError("--idle-gap must be positive")


def simple_report(command, deterministic, state="complete", reasons=None):
    caps = capabilities()
    rep = envelope(command, deterministic, now_ts(), now_ts(), 0, command, {}, [], state, reasons or [], caps, [])
    return rep


def error_report(command, exc, deterministic, state):
    rep = simple_report(command, deterministic, state, [str(exc)])
    rep["warnings"] = [{"code": getattr(exc, "code", "error"), "message": str(exc)}]
    return rep


def cmd_capabilities(args):
    rep = simple_report("capabilities", args.deterministic)
    caps = capabilities()
    rep["capabilities"] = caps
    rep["summary"] = {"mode": caps["mode"], "python": caps["python"], "python_ok": caps["python_ok"]}
    rep["execution"]["limitations"] = [u["effect"] for u in caps["unavailable"]]
    return rep, EXIT_OK


def cmd_detect(args):
    from . import adapters
    from .errors import UsageError
    from .inputs import check_input_file, display_ref
    real, size = check_input_file(args.path, 64 * 1024 ** 3)
    info = adapters.detect(real)
    rep = simple_report("detect", args.deterministic)
    rep["detection"] = dict(info, ref=display_ref(args.path), bytes=size)
    rep["summary"] = {"provider": info.get("provider"), "format": info.get("format"),
                      "confidence": info.get("confidence")}
    rep["scope"] = {"command": "detect", "inputs": [display_ref(args.path)]}
    if info.get("provider") is None:
        rep["unresolved_questions"] = ["Format not recognized. For generic JSON or JSONL pass a --mapping file to "
                                       "analyze."]
    _ = UsageError
    return rep, EXIT_OK


def cmd_analyze(args):
    from . import analyze
    opts = _opts_from(args)
    _validate_numbers(opts)
    rep, code, _ctx = analyze.run(opts)
    if args.fail_on:
        floor = SEVERITY_ORDER.index(args.fail_on)
        hit = [f["id"] for f in rep["findings"] if SEVERITY_ORDER.index(f["severity"]) >= floor]
        rep["gate"] = {"fail_on": args.fail_on, "failed": bool(hit), "findings": hit}
        if hit:
            code = EXIT_GATE
    return rep, code


def cmd_pricing(args):
    import json
    from . import pricing
    from .errors import UsageError
    rep = simple_report("pricing", args.deterministic)
    if args.action == "validate":
        if not args.file:
            raise UsageError("pricing validate requires a FILE")
        from .inputs import check_input_file
        real, _ = check_input_file(args.file, 16 * 1024 * 1024)
        try:
            with open(real, "r", encoding="utf-8") as fh:
                doc = json.load(fh)
            errs = pricing.validate_table(doc)
        except ValueError:
            errs = ["not valid JSON"]
        rep["pricing"] = {"file": os.path.basename(args.file), "valid": not errs, "errors": errs}
        rep["summary"] = {"valid": not errs, "errors": len(errs)}
        if errs:
            rep["status"] = {"state": "failed", "reasons": errs[:10]}
            return rep, EXIT_GATE
        return rep, EXIT_OK
    tables = pricing.load_tables([args.file] if args.file else None)
    rep["pricing"] = {"tables": pricing.show(tables), "disclaimer": pricing.DISCLAIMER}
    rep["summary"] = {"tables": len(tables), "models": sum(len(t["models"]) for t in tables)}
    return rep, EXIT_OK


COMMANDS = {
    "capabilities": (cmd_capabilities, "TokenLens capabilities"),
    "detect": (cmd_detect, "TokenLens format detection"),
    "analyze": (cmd_analyze, None),
    "pricing": (cmd_pricing, "TokenLens price tables"),
}


def _emit(rep, args, code):
    title = COMMANDS.get(args.command, (None, "TokenLens report"))[1]
    md = render_analyze(rep, args.detail) if args.command == "analyze" and "usage" in rep \
        else render_generic(rep, title or "TokenLens report", args.detail)
    js = to_json(rep)
    if getattr(args, "json_out", None):
        write_atomic(args.json_out, js, args.overwrite)
    if getattr(args, "md_out", None):
        write_atomic(args.md_out, md, args.overwrite)
    out = js if args.format == "json" else md
    try:
        sys.stdout.write(out)
    except UnicodeEncodeError:
        sys.stdout.buffer.write(out.encode("utf-8", "replace"))
    sys.stdout.flush()
    return code


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help(sys.stderr)
        return EXIT_USAGE
    handler = COMMANDS.get(args.command)
    if handler is None:
        try:
            from . import extra_commands
            handler = extra_commands.COMMANDS.get(args.command)
            if handler:
                COMMANDS[args.command] = handler
        except ImportError:
            handler = None
    if handler is None:
        parser.print_help(sys.stderr)
        return EXIT_USAGE
    try:
        rep, code = handler[0](args)
        return _emit(rep, args, code)
    except TokenLensError as exc:
        sys.stderr.write("token-lens: %s\n" % exc)
        if exc.exit_code == EXIT_USAGE:
            return EXIT_USAGE
        state = "blocked" if exc.exit_code == EXIT_BLOCKED else "failed"
        try:
            return _emit(error_report(args.command, exc, getattr(args, "deterministic", False), state), args, exc.exit_code)
        except TokenLensError:
            return exc.exit_code
    except KeyboardInterrupt:
        sys.stderr.write("token-lens: interrupted\n")
        return EXIT_FAILED
    except Exception as exc:  # internal error: report without a stack trace unless --debug
        if getattr(args, "debug", False):
            traceback.print_exc()
        sys.stderr.write("token-lens: internal error (%s); rerun with --debug for details\n" % exc.__class__.__name__)
        try:
            return _emit(error_report(args.command, exc.__class__.__name__, getattr(args, "deterministic", False),
                                      "failed"), args, EXIT_FAILED)
        except Exception:
            return EXIT_FAILED
