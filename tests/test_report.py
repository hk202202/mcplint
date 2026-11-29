import json

from mcplint.engine import should_fail
from mcplint.model import Finding, LintConfig
from mcplint.report import make_report, render
from mcplint.rules import RULES
from tests.helpers import clean_tool, findings_for, make_catalog


def _finding(severity: str, rule_id: str = "description-empty") -> Finding:
    return Finding(rule_id, severity, "Message.", "Fix it.", "tool", "demo", "/tools/0")


def test_table_includes_the_fix_and_a_clean_catalog_says_none() -> None:
    raw = clean_tool(description="")
    report = make_report(make_catalog(raw), findings_for(make_catalog(raw)), LintConfig())
    text = render(report, "table")
    assert "description-empty" in text
    assert "fix:" in text
    assert "findings: 1 (1 error, 0 warnings, 0 notes)" in text
    clean = make_report(make_catalog(clean_tool()), [], LintConfig())
    assert "findings: none" in render(clean, "table")


def test_json_shape() -> None:
    catalog = make_catalog(
        clean_tool(description=""),
        server={"name": "demo", "version": "1"},
    )
    report = make_report(catalog, findings_for(catalog), LintConfig(ignore=frozenset({"schema-no-type"})))
    payload = json.loads(render(report, "json"))
    assert payload["server"]["name"] == "demo"
    assert payload["summary"]["error"] == 1
    assert payload["findings"][0]["ruleId"] == "description-empty"
    assert payload["findings"][0]["fix"]
    assert payload["context"]["estimatedTokens"] > 0
    assert payload["ignored"] == ["schema-no-type"]
    assert payload["thresholds"]["minDescriptionChars"] == 20


def test_sarif_shape() -> None:
    catalog = make_catalog(clean_tool("Get File"))
    findings = findings_for(catalog)
    report = make_report(catalog, findings, LintConfig())
    document = json.loads(render(report, "sarif"))
    assert document["version"] == "2.1.0"
    run = document["runs"][0]
    rule_ids = {rule["id"] for rule in run["tool"]["driver"]["rules"]}
    assert rule_ids == {rule.id for rule in RULES}
    assert len(run["results"]) == len(findings)
    assert run["results"][0]["level"] == "error"
    assert run["results"][0]["ruleId"] == "name-invalid"
    assert run["tool"]["driver"]["name"] == "mcplint"


def test_fail_on_thresholds() -> None:
    error = [_finding("error")]
    warning = [_finding("warning", "description-too-short")]
    note = [_finding("note", "name-duplicate")]
    assert should_fail(error, "error")
    assert not should_fail(warning, "error")
    assert should_fail(warning, "warning")
    assert should_fail(note, "note")
    assert not should_fail(error, "none")
    assert not should_fail([], "error")


def test_ignore_drops_a_rule_but_keeps_the_others() -> None:
    raw = clean_tool("delete_file", "", annotations={})
    catalog = make_catalog(raw)
    ids = [
        item.rule_id
        for item in findings_for(catalog, ignore=frozenset({"description-empty"}))
    ]
    assert "description-empty" not in ids
    assert "annotation-destructive-missing" in ids
