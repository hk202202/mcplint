"""Run the built-in rules and decide whether a CI run should fail."""

from __future__ import annotations

from mcplint.model import Catalog, Finding, LintConfig, finding_sort_key
from mcplint.rules import RULES

_RANK = {"note": 1, "warning": 2, "error": 3}


def lint(catalog: Catalog, config: LintConfig | None = None) -> list[Finding]:
    """Return findings for ``catalog``, highest severity first."""

    active = config or LintConfig()
    findings: list[Finding] = []
    ignored = active.ignore
    for rule in RULES:
        if rule.id in ignored:
            continue
        findings.extend(rule.check(catalog, active))
    findings.sort(key=finding_sort_key)
    return findings


def should_fail(findings: list[Finding], fail_on: str) -> bool:
    """True when a finding is at least as serious as ``fail_on``.

    ``fail_on`` is ``error``, ``warning``, ``note``, or ``none``. ``warning``
    fails on warnings and errors. ``none`` never fails on findings.
    """

    if fail_on == "none":
        return False
    threshold = _RANK[fail_on]
    return any(_RANK.get(finding.severity, 0) >= threshold for finding in findings)
