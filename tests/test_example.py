from collections import Counter
from pathlib import Path

import pytest

from mcplint.engine import lint
from mcplint.manifest import load_manifest
from mcplint.rules import RULES
from tests.helpers import alarm, run_cli

ROOT = Path(__file__).resolve().parents[1]

# The example catalog is the demo. Every rule except the opt-in context budget
# has to fire here, or the README sample is no longer showing that rule.
EXPECTED = {
    "annotation-destructive-mismatch": 1,
    "annotation-destructive-missing": 3,
    "description-empty": 2,
    "description-hidden-unicode": 1,
    "description-injection": 1,
    "description-too-long": 1,
    "description-too-short": 1,
    "name-duplicate": 2,
    "name-invalid": 2,
    "schema-additional-properties": 3,
    "schema-no-properties": 2,
    "schema-no-type": 1,
    "schema-untyped-property": 1,
}


def test_flawed_manifest_trips_each_rule_once_per_designed_case() -> None:
    catalog = load_manifest(ROOT / "examples" / "flawed.manifest.json")
    found = Counter(finding.rule_id for finding in lint(catalog))
    assert dict(found) == EXPECTED
    assert set(EXPECTED) == {rule.id for rule in RULES} - {"context-budget"}


def test_readme_embeds_the_live_demo_and_rule_list(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(ROOT)
    with alarm():
        code, out, err = run_cli(
            [
                "scan",
                "--stdio",
                "python3 examples/flawed_server.py",
                "--fail-on",
                "none",
                "--timeout",
                "5",
            ]
        )
    assert code == 0, err
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert out in readme
    code, rules, err = run_cli(["rules"])
    assert code == 0, err
    assert rules in readme


def test_tight_budget_flags_the_example_catalog() -> None:
    from mcplint.model import LintConfig

    catalog = load_manifest(ROOT / "examples" / "flawed.manifest.json")
    findings = lint(catalog, LintConfig(max_context_tokens=1))
    assert any(finding.rule_id == "context-budget" for finding in findings)
