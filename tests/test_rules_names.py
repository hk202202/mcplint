from tests.helpers import clean_tool, findings_for, make_catalog, rule_ids


def test_invalid_tool_name() -> None:
    catalog = make_catalog(clean_tool("Get File"))
    findings = findings_for(catalog)
    assert findings[0].rule_id == "name-invalid"
    assert "Get File" in findings[0].message
    assert findings[0].severity == "error"


def test_empty_and_missing_names() -> None:
    assert rule_ids(make_catalog(clean_tool(""))) == ["name-invalid"]
    raw = clean_tool()
    del raw["name"]
    findings = findings_for(make_catalog(raw))
    assert any(item.rule_id == "name-invalid" and "missing" in item.message for item in findings)


def test_name_too_long_and_unicode() -> None:
    assert "64" in findings_for(make_catalog(clean_tool("a" * 65)))[0].message
    assert rule_ids(make_catalog(clean_tool("café"))) == ["name-invalid"]
    assert rule_ids(make_catalog(clean_tool("a-b_c1"))) == []


def test_exact_duplicate_is_one_error() -> None:
    catalog = make_catalog(clean_tool("search"), clean_tool("search"))
    findings = [item for item in findings_for(catalog) if item.rule_id == "name-duplicate"]
    assert len(findings) == 1
    assert findings[0].severity == "error"
    assert findings[0].pointer == "/tools/1/name"
    assert "2 times" in findings[0].message


def test_casefold_duplicate_is_a_warning() -> None:
    catalog = make_catalog(clean_tool("Search"), clean_tool("search"))
    findings = [item for item in findings_for(catalog) if item.rule_id == "name-duplicate"]
    assert len(findings) == 1
    assert findings[0].severity == "warning"
    assert "case" in findings[0].message


def test_duplicate_resource_uri_and_display_names_with_spaces() -> None:
    catalog = make_catalog(
        clean_tool(),
        resources=[
            {
                "uri": "note://readme",
                "name": "My Notes",
                "description": "Notes the user saved in the workspace.",
            },
            {
                "uri": "note://readme",
                "name": "My Notes copy",
                "description": "The same notes listed a second time on purpose.",
            },
        ],
    )
    findings = findings_for(catalog)
    assert [item.rule_id for item in findings] == ["name-duplicate"]
    assert findings[0].kind == "resource"
    assert "note://readme" in findings[0].message


def test_prompt_and_argument_names() -> None:
    catalog = make_catalog(
        clean_tool(),
        prompts=[
            {
                "name": "do thing",
                "description": "Summarize the document the user already selected.",
                "arguments": [
                    {"name": "bad name", "description": "Topic to keep in the summary.", "required": True},
                    {"name": "topic", "description": "Topic to keep in the summary.", "required": True},
                    {"name": "topic", "description": "Topic to keep in the summary.", "required": False},
                ],
            }
        ],
    )
    findings = findings_for(catalog)
    invalid = [item for item in findings if item.rule_id == "name-invalid"]
    duplicate = [item for item in findings if item.rule_id == "name-duplicate"]
    assert {item.pointer for item in invalid} == {
        "/prompts/0/name",
        "/prompts/0/arguments/0/name",
    }
    assert len(duplicate) == 1
    assert duplicate[0].argument == "topic"
    assert duplicate[0].name == "do thing"


def test_blank_resource_uri() -> None:
    catalog = make_catalog(
        clean_tool(),
        resources=[
            {
                "uri": "has space",
                "name": "Broken",
                "description": "A resource whose URI contains a space.",
            }
        ],
    )
    findings = findings_for(catalog)
    assert findings[0].rule_id == "name-invalid"
    assert "URI" in findings[0].message
