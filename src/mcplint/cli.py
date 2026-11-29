"""Command line interface for mcplint."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from mcplint import __version__
from mcplint.engine import lint, should_fail
from mcplint.manifest import ManifestError, load_manifest
from mcplint.model import LintConfig
from mcplint.report import make_report, render, render_rules
from mcplint.rules import RULES_BY_ID
from mcplint.stdio import ProbeError, probe_stdio


class UsageError(Exception):
    """The command line was understood but not usable."""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mcplint",
        description="Lint and smoke-test MCP servers.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "examples:\n"
            '  mcplint scan --stdio "python examples/flawed_server.py"\n'
            "  mcplint scan --manifest examples/flawed.manifest.json --format sarif -o mcplint.sarif\n"
            "  mcplint scan --manifest examples/flawed.manifest.json --fail-on warning\n"
            "  mcplint rules\n"
        ),
    )
    parser.add_argument("--version", action="version", version=f"mcplint {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    scan = sub.add_parser("scan", help="Lint a live stdio server or an offline manifest")
    source = scan.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--stdio",
        metavar="CMD",
        help="Command that starts an MCP server on stdin/stdout. Split with shlex, not a shell.",
    )
    source.add_argument(
        "--manifest",
        metavar="PATH",
        help="Offline catalog: a tools/list dump or a JSON object with tools, resources, and prompts.",
    )
    scan.add_argument(
        "--format",
        choices=("table", "json", "sarif"),
        default="table",
        help="Report format (default: table).",
    )
    scan.add_argument("--output", "-o", metavar="PATH", help="Write the report to this file.")
    scan.add_argument(
        "--fail-on",
        choices=("error", "warning", "note", "none"),
        default="error",
        help="Exit 1 when a finding is at least this severe (default: error).",
    )
    scan.add_argument(
        "--timeout",
        type=float,
        default=10,
        help="Seconds to wait for each stdio response (default: 10).",
    )
    scan.add_argument(
        "--min-description-chars",
        type=int,
        default=20,
        help="Warn when a description is shorter than this (default: 20). 0 disables the check.",
    )
    scan.add_argument(
        "--max-description-tokens",
        type=int,
        default=256,
        help="Warn when a description estimates above this many tokens (default: 256). 0 disables.",
    )
    scan.add_argument(
        "--max-context-tokens",
        type=int,
        default=8000,
        help="Warn when the catalog estimates above this many tokens (default: 8000). 0 disables.",
    )
    scan.add_argument(
        "--ignore",
        default="",
        help="Comma-separated rule ids to skip.",
    )
    scan.add_argument("--no-color", action="store_true", help="Never color the table.")

    rules = sub.add_parser("rules", help="List built-in rules")
    rules.add_argument("--format", choices=("table", "json"), default="table")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        return int(code) if isinstance(code, int) else (0 if code is None else 2)
    try:
        if args.command == "rules":
            sys.stdout.write(render_rules(args.format))
            return 0
        return _scan(args)
    except (ProbeError, ManifestError, UsageError) as exc:
        print(f"mcplint: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"mcplint: {exc}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 0
    except KeyboardInterrupt:
        return 130


def _scan(args: argparse.Namespace) -> int:
    ignore = _parse_ignore(args.ignore)
    unknown = sorted(ignore - set(RULES_BY_ID))
    if unknown:
        known = ", ".join(rule_id for rule_id in RULES_BY_ID)
        raise UsageError(f"unknown rule: {', '.join(unknown)}. Known rules: {known}")
    if args.timeout <= 0:
        raise UsageError("timeout must be positive")
    if args.min_description_chars < 0:
        raise UsageError("--min-description-chars cannot be negative")
    if args.max_description_tokens < 0 or args.max_context_tokens < 0:
        raise UsageError("token limits cannot be negative")
    config = LintConfig(
        min_description_chars=args.min_description_chars,
        max_description_tokens=args.max_description_tokens,
        max_context_tokens=args.max_context_tokens,
        ignore=ignore,
    )
    if args.stdio:
        catalog = probe_stdio(args.stdio, timeout=args.timeout)
    else:
        catalog = load_manifest(Path(args.manifest))
    findings = lint(catalog, config)
    report = make_report(catalog, findings, config)
    color = _use_color(args) and args.format == "table"
    text = render(report, args.format, color=color)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"wrote {args.output}", file=sys.stderr)
    else:
        sys.stdout.write(text)
    if should_fail(findings, args.fail_on):
        return 1
    return 0


def _parse_ignore(value: str) -> frozenset[str]:
    return frozenset(part.strip() for part in value.split(",") if part.strip())


def _use_color(args: argparse.Namespace) -> bool:
    if args.no_color or os.environ.get("NO_COLOR"):
        return False
    return sys.stdout.isatty()
