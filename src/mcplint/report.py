"""Render a lint report as a table, JSON, or SARIF 2.1.0."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

from mcplint import __version__
from mcplint.model import Catalog, Finding, LintConfig
from mcplint.rules import RULES
from mcplint.tokens import TokenItem, catalog_tokens

_COLOR = {"error": "\033[31m", "warning": "\033[33m", "note": "\033[36m"}
_RESET = "\033[0m"


@dataclass(frozen=True, slots=True)
class Report:
    catalog: Catalog
    findings: list[Finding]
    total_tokens: int
    token_items: tuple[TokenItem, ...]
    min_description_chars: int
    max_description_tokens: int
    max_context_tokens: int
    ignored: tuple[str, ...]


def make_report(
    catalog: Catalog, findings: list[Finding], config: LintConfig
) -> Report:
    total, items = catalog_tokens(catalog)
    return Report(
        catalog=catalog,
        findings=findings,
        total_tokens=total,
        token_items=items,
        min_description_chars=config.min_description_chars,
        max_description_tokens=config.max_description_tokens,
        max_context_tokens=config.max_context_tokens,
        ignored=tuple(sorted(config.ignore)),
    )


def render(report: Report, fmt: str, *, color: bool = False) -> str:
    if fmt == "json":
        return render_json(report)
    if fmt == "sarif":
        return render_sarif(report)
    return render_table(report, color=color)


def render_table(report: Report, *, color: bool = False) -> str:
    catalog = report.catalog
    lines = [
        f"mcplint {__version__}",
        f"source: {catalog.source_kind} {catalog.source_label}",
        _server_line(catalog),
        _catalog_line(catalog),
        _context_line(report.total_tokens, report.max_context_tokens),
        "",
    ]
    if not report.findings:
        lines.append("findings: none")
        return "\n".join(lines) + "\n"
    for index, finding in enumerate(report.findings):
        if index:
            lines.append("")
        severity = f"{finding.severity:<7}"
        if color:
            paint = _COLOR.get(finding.severity, "")
            severity = f"{paint}{finding.severity:<7}{_RESET}"
        lines.append(f"{severity}  {finding.rule_id}")
        lines.append(f"         at {_where(finding)}")
        lines.append(f"         {finding.message}")
        lines.append(f"         fix: {finding.fix}")
    lines.append("")
    lines.append(summary_line(report.findings))
    return "\n".join(lines) + "\n"


def render_json(report: Report) -> str:
    catalog = report.catalog
    counts = _counts(report.findings)
    payload = {
        "version": __version__,
        "source": {"kind": catalog.source_kind, "label": catalog.source_label},
        "server": {
            "name": catalog.server_name,
            "version": catalog.server_version,
            "protocolVersion": catalog.protocol_version,
            "capabilities": catalog.capabilities,
            "instructions": catalog.instructions,
        },
        "counts": {
            "tools": len(catalog.tools),
            "resources": len(catalog.resources),
            "prompts": len(catalog.prompts),
            "toolsStatus": catalog.tools_status,
            "resourcesStatus": catalog.resources_status,
            "promptsStatus": catalog.prompts_status,
        },
        "context": {
            "estimatedTokens": report.total_tokens,
            "budget": report.max_context_tokens,
            "items": [
                {"kind": item.kind, "name": item.name, "estimatedTokens": item.tokens}
                for item in report.token_items
            ],
        },
        "thresholds": {
            "minDescriptionChars": report.min_description_chars,
            "maxDescriptionTokens": report.max_description_tokens,
            "maxContextTokens": report.max_context_tokens,
        },
        "ignored": list(report.ignored),
        "findings": [_finding_json(finding) for finding in report.findings],
        "summary": {
            "error": counts["error"],
            "warning": counts["warning"],
            "note": counts["note"],
            "total": len(report.findings),
        },
    }
    return json.dumps(payload, indent=2, ensure_ascii=True) + "\n"


def render_sarif(report: Report) -> str:
    artifact = _artifact_uri(report.catalog)
    rules = [
        {
            "id": rule.id,
            "shortDescription": {"text": rule.summary},
            "fullDescription": {"text": rule.summary},
            "help": {"text": rule.fix},
            "defaultConfiguration": {"level": rule.severity},
        }
        for rule in RULES
    ]
    results = []
    for finding in report.findings:
        location: dict[str, Any] = {
            "logicalLocations": [
                {
                    "name": finding.name,
                    "kind": finding.kind,
                    "fullyQualifiedName": finding.label,
                }
            ]
        }
        if artifact:
            physical: dict[str, Any] = {"artifactLocation": {"uri": artifact}}
            if finding.line:
                physical["region"] = {"startLine": finding.line, "startColumn": 1}
            location["physicalLocation"] = physical
        results.append(
            {
                "ruleId": finding.rule_id,
                "level": finding.severity,
                "message": {"text": finding.message},
                "locations": [location],
                "properties": {"fix": finding.fix, "jsonPointer": finding.pointer},
            }
        )
    document = {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "mcplint",
                        "version": __version__,
                        "informationUri": "https://github.com/hk202202/mcplint",
                        "rules": rules,
                    }
                },
                "results": results,
            }
        ],
    }
    return json.dumps(document, indent=2, ensure_ascii=True) + "\n"


def render_rules(fmt: str) -> str:
    if fmt == "json":
        payload = [
            {
                "id": rule.id,
                "severity": rule.severity,
                "summary": rule.summary,
                "fix": rule.fix,
            }
            for rule in RULES
        ]
        return json.dumps(payload, indent=2) + "\n"
    id_width = max(len("id"), *(len(rule.id) for rule in RULES))
    severity_width = max(len("severity"), *(len(rule.severity) for rule in RULES))
    lines = [
        f"{'id':<{id_width}}  {'severity':<{severity_width}}  summary",
        f"{'-' * id_width}  {'-' * severity_width}  -------",
    ]
    for rule in RULES:
        lines.append(
            f"{rule.id:<{id_width}}  {rule.severity:<{severity_width}}  {rule.summary}"
        )
    return "\n".join(lines) + "\n"


def summary_line(findings: list[Finding]) -> str:
    if not findings:
        return "findings: none"
    counts = _counts(findings)
    return (
        f"findings: {len(findings)} ("
        f"{_plural(counts['error'], 'error')}, "
        f"{_plural(counts['warning'], 'warning')}, "
        f"{_plural(counts['note'], 'note')})"
    )


def _finding_json(finding: Finding) -> dict[str, Any]:
    location: dict[str, Any] = {
        "kind": finding.kind,
        "name": finding.name,
        "pointer": finding.pointer,
    }
    if finding.argument:
        location["argument"] = finding.argument
    if finding.line:
        location["line"] = finding.line
    return {
        "ruleId": finding.rule_id,
        "severity": finding.severity,
        "message": finding.message,
        "fix": finding.fix,
        "location": location,
    }


def _counts(findings: list[Finding]) -> dict[str, int]:
    counts = {"error": 0, "warning": 0, "note": 0}
    for finding in findings:
        counts[finding.severity] = counts.get(finding.severity, 0) + 1
    return counts


def _plural(count: int, word: str) -> str:
    if count == 1:
        return f"{count} {word}"
    return f"{count} {word}s"


def _server_line(catalog: Catalog) -> str:
    text = f"server: {catalog.server_name or 'unknown'}"
    if catalog.server_version:
        text += f" {catalog.server_version}"
    if catalog.protocol_version:
        text += f" (protocol {catalog.protocol_version})"
    return text


def _catalog_line(catalog: Catalog) -> str:
    parts = [
        _count_phrase(len(catalog.tools), catalog.tools_status, "tool", "tools"),
        _count_phrase(
            len(catalog.resources), catalog.resources_status, "resource", "resources"
        ),
        _count_phrase(len(catalog.prompts), catalog.prompts_status, "prompt", "prompts"),
    ]
    return "catalog: " + ", ".join(parts)


def _count_phrase(count: int, status: str, singular: str, plural: str) -> str:
    if status == "unsupported":
        return f"{plural} unsupported"
    if count == 1:
        return f"1 {singular}"
    return f"{count} {plural}"


def _context_line(total: int, budget: int) -> str:
    if budget > 0:
        return f"context: {total} tokens estimated (budget {budget})"
    return f"context: {total} tokens estimated"


def _where(finding: Finding) -> str:
    text = finding.label
    if finding.pointer and finding.line:
        return f"{text}  ({finding.pointer}, line {finding.line})"
    if finding.pointer:
        return f"{text}  ({finding.pointer})"
    if finding.line:
        return f"{text}  (line {finding.line})"
    return text


def _artifact_uri(catalog: Catalog) -> str | None:
    if catalog.source_kind != "manifest" or not catalog.source_label:
        return None
    return quote(Path(catalog.source_label).as_posix(), safe="/:@")
