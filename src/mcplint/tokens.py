"""Rough token estimates for MCP catalogs.

This is not a model tokenizer. It uses the usual "about four characters per
token" rule, rounded up, which is stable and good enough to spot a description
or a tool list that will crowd the context window.
"""

from __future__ import annotations

import json
from typing import Any

from mcplint.model import Catalog, TokenItem


def estimate_tokens(text: str) -> int:
    """Return the estimated token count of ``text``.

    Empty text is zero. Any other string is ``(len(text) + 3) // 4``.
    """

    if not text:
        return 0
    return (len(text) + 3) // 4


def estimate_json_tokens(value: Any) -> int:
    """Estimate tokens of a compact JSON encoding of ``value``."""

    encoded = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    return estimate_tokens(encoded)


def catalog_tokens(catalog: Catalog) -> tuple[int, tuple[TokenItem, ...]]:
    """Estimate tokens a host adds to the context when it lists this catalog.

    Each tool, resource, and prompt contributes the tokens of its raw JSON
    object. Server instructions contribute the tokens of their text.
    """

    items: list[TokenItem] = []
    if catalog.instructions:
        items.append(
            TokenItem("server", "instructions", estimate_tokens(catalog.instructions))
        )
    for tool in catalog.tools:
        items.append(TokenItem("tool", tool.name, estimate_json_tokens(tool.raw)))
    for resource in catalog.resources:
        label = resource.uri or resource.name
        items.append(TokenItem("resource", label, estimate_json_tokens(resource.raw)))
    for prompt in catalog.prompts:
        items.append(TokenItem("prompt", prompt.name, estimate_json_tokens(prompt.raw)))
    return sum(item.tokens for item in items), tuple(items)
