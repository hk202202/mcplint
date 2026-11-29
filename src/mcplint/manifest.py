"""Load an offline MCP catalog from a tools/list dump or a combined manifest."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mcplint.model import Catalog, Prompt, Resource, Tool


class ManifestError(Exception):
    """The manifest file is missing or not shaped like an MCP catalog."""


def load_manifest(path: Path) -> Catalog:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ManifestError(f"could not read {path}: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ManifestError(f"{path}: invalid JSON ({exc})") from exc
    return catalog_from_data(
        data,
        source_kind="manifest",
        source_label=str(path),
        source_text=text,
    )


def catalog_from_data(
    data: Any,
    *,
    source_kind: str,
    source_label: str,
    source_text: str | None = None,
    tools_status: str = "ok",
    resources_status: str = "ok",
    prompts_status: str = "ok",
) -> Catalog:
    """Build a catalog from a manifest mapping or a bare list of tools.

    Accepted shapes:

    * ``{"tools": [...], "resources": [...], "prompts": [...]}``
    * a ``tools/list`` result, ``{"tools": [...]}``
    * a JSON-RPC envelope whose ``result`` holds one of those
    * a bare JSON list of tools
    """

    payload = _unwrap(data)
    tool_list = _object_list(payload, "tools")
    resource_list = _object_list(payload, "resources")
    prompt_list = _object_list(payload, "prompts")

    info = payload.get("serverInfo") or {}
    if info is None:
        info = {}
    if not isinstance(info, dict):
        raise ManifestError("serverInfo must be an object")

    instructions = payload.get("instructions")
    if instructions is not None and not isinstance(instructions, str):
        raise ManifestError("instructions must be a string")

    protocol = payload.get("protocolVersion")
    if protocol is not None and not isinstance(protocol, str):
        protocol = None

    capabilities = payload.get("capabilities")
    if not isinstance(capabilities, dict):
        capabilities = {}

    tools = tuple(
        Tool(name=_string_field(raw, "name"), raw=raw, index=index)
        for index, raw in enumerate(tool_list)
    )
    resources = tuple(
        Resource(
            name=_string_field(raw, "name"),
            uri=_string_field(raw, "uri"),
            raw=raw,
            index=index,
        )
        for index, raw in enumerate(resource_list)
    )
    prompts = tuple(
        Prompt(
            name=_string_field(raw, "name"),
            raw=raw,
            index=index,
            arguments=_arguments(raw, index),
        )
        for index, raw in enumerate(prompt_list)
    )
    return Catalog(
        tools=tools,
        resources=resources,
        prompts=prompts,
        server_name=info.get("name") if isinstance(info.get("name"), str) else None,
        server_version=info.get("version") if isinstance(info.get("version"), str) else None,
        protocol_version=protocol,
        instructions=instructions if isinstance(instructions, str) else None,
        capabilities=capabilities,
        source_kind=source_kind,
        source_label=source_label,
        source_text=source_text,
        tools_status=tools_status,
        resources_status=resources_status,
        prompts_status=prompts_status,
    )


def _unwrap(data: Any) -> dict[str, Any]:
    if isinstance(data, list):
        return {"tools": data}
    if not isinstance(data, dict):
        raise ManifestError("manifest must be a JSON object or a list of tools")
    result = data.get("result")
    if isinstance(result, dict) and any(
        key in result for key in ("tools", "resources", "prompts")
    ):
        merged = dict(result)
        for key in ("serverInfo", "protocolVersion", "instructions", "capabilities"):
            if key not in merged and key in data:
                merged[key] = data[key]
        return merged
    return data


def _object_list(data: dict[str, Any], key: str) -> list[dict[str, Any]]:
    if key not in data or data[key] is None:
        return []
    value = data[key]
    if not isinstance(value, list):
        raise ManifestError(f"{key} must be a list")
    objects: list[dict[str, Any]] = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise ManifestError(f"{key}[{index}] must be an object")
        objects.append(item)
    return objects


def _arguments(raw: dict[str, Any], prompt_index: int) -> tuple[dict[str, Any], ...]:
    if "arguments" not in raw or raw["arguments"] is None:
        return ()
    value = raw["arguments"]
    if not isinstance(value, list):
        raise ManifestError(f"prompts[{prompt_index}].arguments must be a list")
    arguments: list[dict[str, Any]] = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise ManifestError(
                f"prompts[{prompt_index}].arguments[{index}] must be an object"
            )
        arguments.append(item)
    return tuple(arguments)


def _string_field(raw: dict[str, Any], key: str) -> str:
    value = raw.get(key)
    return value if isinstance(value, str) else ""
