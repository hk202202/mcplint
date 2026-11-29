"""Catalog and finding types shared by the probe, the rules, and the reporters."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

_KIND_ORDER = {"server": 0, "tool": 1, "resource": 2, "prompt": 3, "catalog": 4}
_SEVERITY_ORDER = {"error": 0, "warning": 1, "note": 2}


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    raw: dict[str, Any]
    index: int


@dataclass(frozen=True, slots=True)
class Resource:
    name: str
    uri: str
    raw: dict[str, Any]
    index: int


@dataclass(frozen=True, slots=True)
class Prompt:
    name: str
    raw: dict[str, Any]
    index: int
    arguments: tuple[dict[str, Any], ...]


@dataclass(frozen=True, slots=True)
class Catalog:
    tools: tuple[Tool, ...]
    resources: tuple[Resource, ...]
    prompts: tuple[Prompt, ...]
    server_name: str | None
    server_version: str | None
    protocol_version: str | None
    instructions: str | None
    capabilities: dict[str, Any]
    source_kind: str
    source_label: str
    source_text: str | None = None
    tools_status: str = "ok"
    resources_status: str = "ok"
    prompts_status: str = "ok"

    def entry_line(self, key: str, value: str, occurrence: int) -> int | None:
        """Best-effort line of the ``occurrence``-th ``"key": value`` pair.

        Manifest scans point SARIF at the entry's line. Stdio scans have no
        file, so this returns None. The lookup tries both JSON escape styles.
        """

        return find_json_line(self.source_text, key, value, occurrence)


@dataclass(frozen=True, slots=True)
class Finding:
    rule_id: str
    severity: str
    message: str
    fix: str
    kind: str
    name: str
    pointer: str
    argument: str | None = None
    line: int | None = None

    @property
    def label(self) -> str:
        if self.argument:
            return f"{self.kind}:{self.name} arg:{self.argument}"
        return f"{self.kind}:{self.name}"


@dataclass(frozen=True, slots=True)
class TokenItem:
    kind: str
    name: str
    tokens: int


@dataclass(frozen=True, slots=True)
class LintConfig:
    min_description_chars: int = 20
    max_description_tokens: int = 256
    max_context_tokens: int = 8000
    ignore: frozenset[str] = frozenset()


def finding_sort_key(finding: Finding) -> tuple[Any, ...]:
    return (
        _SEVERITY_ORDER.get(finding.severity, 9),
        finding.rule_id,
        _KIND_ORDER.get(finding.kind, 9),
        finding.name,
        finding.argument or "",
        finding.pointer,
    )


def find_json_line(
    text: str | None, key: str, value: str, occurrence: int
) -> int | None:
    """Return the 1-based line of a pretty-printed JSON key/value pair."""

    if not text or occurrence < 1:
        return None
    needles: list[str] = []
    for ascii_only in (True, False):
        needle = f'"{key}": {json.dumps(value, ensure_ascii=ascii_only)}'
        if needle not in needles:
            needles.append(needle)
    seen = 0
    for line_number, line in enumerate(text.splitlines(), 1):
        if any(needle in line for needle in needles):
            seen += 1
            if seen == occurrence:
                return line_number
    return None
