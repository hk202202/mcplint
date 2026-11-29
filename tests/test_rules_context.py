from tests.helpers import clean_tool, findings_for, make_catalog


def test_budget_exceeded_names_the_largest_item() -> None:
    catalog = make_catalog(
        clean_tool(),
        clean_tool("write_essay", "e" * 400),
        server={"name": "demo", "version": "1"},
    )
    findings = findings_for(catalog, max_context_tokens=1)
    assert [item.rule_id for item in findings] == ["context-budget"]
    assert "over the budget of 1" in findings[0].message
    assert "write_essay" in findings[0].message
    assert findings[0].kind == "catalog"


def test_under_budget_and_disabled_budget() -> None:
    catalog = make_catalog(clean_tool())
    assert findings_for(catalog, max_context_tokens=100000) == []
    long = make_catalog(clean_tool(description="d" * 2000))
    findings = findings_for(long, max_context_tokens=0)
    assert [item.rule_id for item in findings] == ["description-too-long"]
