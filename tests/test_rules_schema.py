from tests.helpers import clean_tool, findings_for, make_catalog, rule_ids


def _ids(schema: object) -> list[str]:
    raw = clean_tool(inputSchema=schema)
    return rule_ids(make_catalog(raw))


def test_missing_schema() -> None:
    raw = clean_tool()
    del raw["inputSchema"]
    findings = findings_for(make_catalog(raw))
    assert [item.rule_id for item in findings] == ["schema-no-type"]
    assert findings[0].message == "inputSchema is missing."


def test_schema_not_object() -> None:
    findings = findings_for(make_catalog(clean_tool(inputSchema={"type": "string"})))
    assert findings[0].rule_id == "schema-no-type"
    assert "string" in findings[0].message


def test_empty_schema_has_no_type_and_no_properties() -> None:
    assert _ids({}) == ["schema-no-properties", "schema-no-type"]


def test_no_properties_when_object_is_open() -> None:
    assert _ids({"type": "object"}) == ["schema-no-properties"]
    assert _ids({"type": "object", "additionalProperties": True}) == [
        "schema-additional-properties",
        "schema-no-properties",
    ]


def test_closed_tool_with_no_arguments_is_clean() -> None:
    schema = {"type": "object", "properties": {}, "additionalProperties": False}
    assert _ids(schema) == []


def test_untyped_property_and_nested_property() -> None:
    schema = {
        "type": "object",
        "properties": {
            "table": {},
            "child": {"type": "object", "properties": {"flag": {}}},
        },
        "additionalProperties": False,
    }
    findings = findings_for(make_catalog(clean_tool(inputSchema=schema)))
    assert [item.rule_id for item in findings] == [
        "schema-untyped-property",
        "schema-untyped-property",
    ]
    assert [item.pointer.rsplit("/", 1)[-1] for item in findings] == ["flag", "table"]
    assert "table" in findings[1].message


def test_union_type_enum_and_ref_count_as_typed() -> None:
    schema = {
        "type": "object",
        "properties": {
            "value": {"type": ["string", "null"]},
            "mode": {"enum": ["a", "b"]},
            "item": {"$ref": "#/$defs/item"},
        },
        "additionalProperties": False,
    }
    assert _ids(schema) == []


def test_additional_properties_root_and_nested() -> None:
    schema = {
        "type": "object",
        "properties": {
            "options": {
                "type": "object",
                "properties": {"cascade": {"type": "boolean"}},
                "additionalProperties": True,
            }
        },
        "additionalProperties": True,
    }
    findings = findings_for(make_catalog(clean_tool(inputSchema=schema)))
    assert [item.rule_id for item in findings] == [
        "schema-additional-properties",
        "schema-additional-properties",
    ]
    assert findings[0].pointer.endswith("/inputSchema")
    assert findings[1].pointer.endswith("/options")


def test_additional_properties_false_is_clean() -> None:
    assert _ids(
        {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "additionalProperties": False,
        }
    ) == []


def test_properties_not_an_object() -> None:
    findings = findings_for(
        make_catalog(clean_tool(inputSchema={"type": "object", "properties": ["nope"]}))
    )
    assert findings[0].rule_id == "schema-no-properties"
    assert "not an object" in findings[0].message
