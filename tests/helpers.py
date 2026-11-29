"""Shared builders for unit tests. Not a pytest plugin."""

from __future__ import annotations

import io
import signal
from collections.abc import Iterator
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from typing import Any

from mcplint.cli import main
from mcplint.engine import lint
from mcplint.manifest import catalog_from_data
from mcplint.model import Catalog, Finding, LintConfig


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = main(argv)
    return code, stdout.getvalue(), stderr.getvalue()


def closed_schema(**properties: dict[str, Any]) -> dict[str, Any]:
    props = properties or {"text": {"type": "string"}}
    return {"type": "object", "properties": props, "additionalProperties": False}


def clean_tool(
    name: str = "list_notes",
    description: str = "List note titles in the notebook and return them.",
    **overrides: Any,
) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "name": name,
        "description": description,
        "inputSchema": closed_schema(),
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    }
    raw.update(overrides)
    return raw


def make_catalog(
    *tools: dict[str, Any],
    resources: list[dict[str, Any]] | None = None,
    prompts: list[dict[str, Any]] | None = None,
    instructions: str | None = None,
    server: dict[str, Any] | None = None,
) -> Catalog:
    data: dict[str, Any] = {
        "tools": list(tools),
        "resources": list(resources or []),
        "prompts": list(prompts or []),
    }
    if instructions is not None:
        data["instructions"] = instructions
    if server is not None:
        data["serverInfo"] = server
    return catalog_from_data(data, source_kind="manifest", source_label="<test>")


def findings_for(catalog: Catalog, **config: Any) -> list[Finding]:
    return lint(catalog, LintConfig(**config))


def rule_ids(catalog: Catalog, **config: Any) -> list[str]:
    return [finding.rule_id for finding in findings_for(catalog, **config)]


@contextmanager
def alarm(seconds: int = 8) -> Iterator[None]:
    def handle(signum: int, frame: object) -> None:
        raise TimeoutError(f"test exceeded {seconds}s")

    previous = signal.signal(signal.SIGALRM, handle)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
