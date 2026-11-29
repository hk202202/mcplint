import json
from pathlib import Path

import pytest

from mcplint.manifest import ManifestError, load_manifest
from tests.helpers import clean_tool


def test_combined_manifest_and_line_numbers(tmp_path: Path) -> None:
    document = {
        "serverInfo": {"name": "demo", "version": "1.2.3"},
        "protocolVersion": "2025-06-18",
        "instructions": "List the notes in the workspace and stop there.",
        "tools": [clean_tool("delete_file", "Delete one file from the workspace and report it.")],
        "resources": [],
        "prompts": [],
    }
    # Drop the safe annotation so the destructive rule fires and carries a line.
    document["tools"][0]["annotations"] = {}
    path = tmp_path / "tools.json"
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    catalog = load_manifest(path)
    assert catalog.server_name == "demo"
    assert catalog.protocol_version == "2025-06-18"
    assert catalog.tools[0].name == "delete_file"
    line = catalog.entry_line("name", "delete_file", 1)
    assert line is not None
    assert '"name": "delete_file"' in path.read_text().splitlines()[line - 1]


def test_jsonrpc_envelope_and_tools_list_result(tmp_path: Path) -> None:
    tool = clean_tool()
    envelope = {"jsonrpc": "2.0", "id": 1, "result": {"tools": [tool]}}
    path = tmp_path / "envelope.json"
    path.write_text(json.dumps(envelope), encoding="utf-8")
    assert load_manifest(path).tools[0].name == "list_notes"
    listed = tmp_path / "listed.json"
    listed.write_text(json.dumps({"tools": [tool], "nextCursor": None}), encoding="utf-8")
    assert len(load_manifest(listed).tools) == 1


def test_bare_tool_list(tmp_path: Path) -> None:
    path = tmp_path / "bare.json"
    path.write_text(json.dumps([clean_tool(), clean_tool("other_tool")]), encoding="utf-8")
    catalog = load_manifest(path)
    assert [tool.name for tool in catalog.tools] == ["list_notes", "other_tool"]
    assert catalog.resources == ()


def test_invalid_json_and_missing_file(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(ManifestError, match="invalid JSON"):
        load_manifest(path)
    with pytest.raises(ManifestError, match="could not read"):
        load_manifest(tmp_path / "missing.json")


def test_rejects_a_non_object_tool(tmp_path: Path) -> None:
    path = tmp_path / "bad-shape.json"
    path.write_text(json.dumps({"tools": ["nope"]}), encoding="utf-8")
    with pytest.raises(ManifestError, match="tools\\[0\\]"):
        load_manifest(path)


def test_rejects_instructions_that_are_not_a_string(tmp_path: Path) -> None:
    path = tmp_path / "bad-instructions.json"
    path.write_text(json.dumps({"tools": [], "instructions": 1}), encoding="utf-8")
    with pytest.raises(ManifestError, match="instructions"):
        load_manifest(path)
