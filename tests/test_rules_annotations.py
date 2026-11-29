from tests.helpers import clean_tool, findings_for, make_catalog, rule_ids


LONG = "Delete a file from the workspace and report the path that was removed."


def test_delete_without_hint() -> None:
    raw = clean_tool("delete_file", LONG, annotations={})
    findings = findings_for(make_catalog(raw))
    assert [item.rule_id for item in findings] == ["annotation-destructive-missing"]
    assert "delete" in findings[0].message
    assert "destructiveHint" in findings[0].pointer


def test_shell_phrase_in_description() -> None:
    raw = clean_tool(
        "helper",
        "Run a shell command in the workspace root and return stdout to the caller.",
        annotations={},
    )
    findings = findings_for(make_catalog(raw))
    assert findings[0].rule_id == "annotation-destructive-missing"
    assert "shell" in findings[0].message


def test_explicit_destructive_hint_true_is_clean() -> None:
    raw = clean_tool(
        "delete_file",
        LONG,
        annotations={"readOnlyHint": False, "destructiveHint": True},
    )
    assert rule_ids(make_catalog(raw)) == []


def test_explicit_false_hint_is_a_mismatch() -> None:
    raw = clean_tool(
        "exec_payload",
        "Execute the supplied payload and replace the target file.",
        annotations={"destructiveHint": False},
    )
    findings = findings_for(make_catalog(raw))
    assert findings[0].rule_id == "annotation-destructive-mismatch"
    assert findings[0].severity == "error"
    assert "not true" in findings[0].message


def test_readonly_on_a_destructive_tool_is_a_mismatch() -> None:
    raw = clean_tool(
        "delete_file",
        LONG,
        annotations={"readOnlyHint": True, "destructiveHint": True},
    )
    findings = findings_for(make_catalog(raw))
    assert findings[0].rule_id == "annotation-destructive-mismatch"
    assert "readOnlyHint" in findings[0].message


def test_readonly_lookup_and_formatter_are_clean() -> None:
    lookup = clean_tool()
    formatter = clean_tool(
        "format_text",
        "Remove extra whitespace from a paragraph and return the same words.",
    )
    assert rule_ids(make_catalog(lookup, formatter)) == []


def test_run_command_phrase_without_a_destructive_name() -> None:
    raw = clean_tool("helper", "Run a command.", annotations={})
    ids = rule_ids(make_catalog(raw))
    assert "annotation-destructive-missing" in ids
    assert "description-too-short" in ids
