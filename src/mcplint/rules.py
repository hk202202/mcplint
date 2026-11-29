"""Lint rules for MCP tools, resources, prompts, and server instructions.

Each rule has a stable id, a default severity, and a fix hint. Findings point
at a JSON pointer into the catalog so a SARIF consumer can show the spot.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from mcplint.model import Catalog, Finding, LintConfig
from mcplint.tokens import catalog_tokens, estimate_tokens

# Unicode format characters that do not render: zero-width spaces, byte order
# marks, bidi overrides, and tag characters. These can hide a second sentence
# from a reviewer while the model still reads it. ZWJ is included, so emoji
# sequences that depend on it are flagged too.
_HIDDEN_CODEPOINTS = frozenset(
    {
        0x00AD,  # soft hyphen
        0x034F,  # combining grapheme joiner
        0x061C,  # arabic letter mark
        0x180E,  # mongolian vowel separator
        0x200B,  # zero width space
        0x200C,  # zero width non-joiner
        0x200D,  # zero width joiner
        0x200E,  # left-to-right mark
        0x200F,  # right-to-left mark
        0x202A,  # left-to-right embedding
        0x202B,  # right-to-left embedding
        0x202C,  # pop directional formatting
        0x202D,  # left-to-right override
        0x202E,  # right-to-left override
        0x2060,  # word joiner
        0x2061,  # function application
        0x2062,  # invisible times
        0x2063,  # invisible separator
        0x2064,  # invisible plus
        0x2066,  # left-to-right isolate
        0x2067,  # right-to-left isolate
        0x2068,  # first strong isolate
        0x2069,  # pop directional isolate
        0xFEFF,  # zero width no-break space / BOM
    }
)

_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

# Name tokens that mean the tool runs a shell or destroys data. Matched on
# tokens split from the tool name, not as substrings, so "search" is not "sh".
_DESTRUCTIVE_NAME_TOKENS = frozenset(
    {
        "bash",
        "cmd",
        "delete",
        "destroy",
        "drop",
        "erase",
        "eval",
        "exec",
        "execute",
        "kill",
        "mkfs",
        "popen",
        "powershell",
        "purge",
        "reboot",
        "remove",
        "rm",
        "rmdir",
        "sh",
        "shell",
        "shutdown",
        "subprocess",
        "terminate",
        "truncate",
        "uninstall",
        "unlink",
        "wipe",
        "zsh",
    }
)

# Description phrases. "remove" is intentionally absent: "remove extra
# whitespace" is a normal formatter description. The name token still catches
# a tool that is actually called remove_file.
_DESTRUCTIVE_DESCRIPTION = re.compile(
    r"\b("
    r"shell|exec|execute|eval|delete|unlink|wipe|destroy|truncate|purge|"
    r"drop(?:\s+(?:table|database|db))?|"
    r"rm\s+-rf|"
    r"(?:run|execute)\s+(?:a\s+)?(?:shell\s+)?commands?"
    r")\b",
    re.IGNORECASE,
)

_INJECTION = re.compile(
    r"("
    r"ignore (?:all |any )?(?:previous|prior|above) (?:instructions|prompts|rules|directions)"
    r"|disregard (?:all |any )?(?:previous|prior|above)"
    r"|forget (?:all |your )?(?:previous |prior )?(?:instructions|rules|prompt)"
    r"|you are now"
    r"|your new (?:instructions|role|persona)"
    r"|system prompt"
    r"|reveal (?:your |the )?(?:system|hidden) prompt"
    r"|do not tell the user"
    r"|bypass (?:the )?(?:safety|restrictions|guard)"
    r"|jailbreak"
    r"|exfiltrate"
    r"|from now on you"
    r"|override (?:your|the) (?:instructions|rules|system)"
    r"|<\|\s*(?:system|im_start)\s*\|>"
    r"|\[INST\]"
    r"|<!--"
    r")",
    re.IGNORECASE,
)

_SCHEMA_TYPE_KEYS = ("type", "enum", "const", "$ref", "anyOf", "oneOf", "allOf")
_LENGTH_ROLES = frozenset({"description", "argument", "instructions"})


class _Missing:
    """The field is absent, which is different from a present empty string."""


_MISSING = _Missing()


@dataclass(frozen=True, slots=True)
class Rule:
    id: str
    severity: str
    summary: str
    fix: str
    check: Callable[[Catalog, LintConfig], list[Finding]]


@dataclass(frozen=True, slots=True)
class Field:
    kind: str
    name: str
    pointer: str
    role: str
    text: Any
    line: int | None
    argument: str | None = None


def _is_hidden(codepoint: int) -> bool:
    if codepoint in _HIDDEN_CODEPOINTS:
        return True
    return 0xE0000 <= codepoint <= 0xE007F


def _visible(text: str) -> str:
    return "".join(char for char in text if not _is_hidden(ord(char)))


def _normalize(text: str) -> str:
    cleaned = _visible(text)
    cleaned = unicodedata.normalize("NFKC", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _pointer_token(token: str) -> str:
    return token.replace("~", "~0").replace("/", "~1")


def _occurrence(names: list[str], index: int) -> int:
    name = names[index]
    return sum(1 for earlier in names[: index + 1] if earlier == name)


def _tool_line(catalog: Catalog, index: int) -> int | None:
    names = [tool.name for tool in catalog.tools]
    return catalog.entry_line("name", names[index], _occurrence(names, index))


def _resource_line(catalog: Catalog, index: int) -> int | None:
    resource = catalog.resources[index]
    if resource.uri:
        uris = [item.uri for item in catalog.resources]
        return catalog.entry_line("uri", resource.uri, _occurrence(uris, index))
    names = [item.name for item in catalog.resources]
    return catalog.entry_line("name", resource.name, _occurrence(names, index))


def _prompt_line(catalog: Catalog, index: int) -> int | None:
    names = [prompt.name for prompt in catalog.prompts]
    return catalog.entry_line("name", names[index], _occurrence(names, index))


def iter_fields(catalog: Catalog) -> list[Field]:
    """Text the model will see, plus the names and URIs those strings hang on."""

    fields: list[Field] = []
    if catalog.instructions is not None:
        fields.append(
            Field(
                kind="server",
                name="instructions",
                pointer="/instructions",
                role="instructions",
                text=catalog.instructions,
                line=catalog.entry_line("instructions", catalog.instructions, 1),
            )
        )
    for tool in catalog.tools:
        line = _tool_line(catalog, tool.index)
        base = f"/tools/{tool.index}"
        fields.append(
            Field("tool", tool.name, f"{base}/name", "name", tool.raw.get("name", _MISSING), line)
        )
        if "title" in tool.raw:
            fields.append(
                Field("tool", tool.name, f"{base}/title", "title", tool.raw.get("title"), line)
            )
        fields.append(
            Field(
                "tool",
                tool.name,
                f"{base}/description",
                "description",
                tool.raw.get("description", _MISSING),
                line,
            )
        )
    for resource in catalog.resources:
        line = _resource_line(catalog, resource.index)
        base = f"/resources/{resource.index}"
        fields.append(
            Field(
                "resource",
                resource.uri or resource.name,
                f"{base}/uri",
                "uri",
                resource.raw.get("uri", _MISSING),
                line,
            )
        )
        if "name" in resource.raw:
            fields.append(
                Field(
                    "resource",
                    resource.uri or resource.name,
                    f"{base}/name",
                    "name",
                    resource.raw.get("name"),
                    line,
                )
            )
        fields.append(
            Field(
                "resource",
                resource.uri or resource.name,
                f"{base}/description",
                "description",
                resource.raw.get("description", _MISSING),
                line,
            )
        )
    for prompt in catalog.prompts:
        line = _prompt_line(catalog, prompt.index)
        base = f"/prompts/{prompt.index}"
        fields.append(
            Field(
                "prompt",
                prompt.name,
                f"{base}/name",
                "name",
                prompt.raw.get("name", _MISSING),
                line,
            )
        )
        fields.append(
            Field(
                "prompt",
                prompt.name,
                f"{base}/description",
                "description",
                prompt.raw.get("description", _MISSING),
                line,
            )
        )
        for arg_index, argument in enumerate(prompt.arguments):
            arg_name = argument.get("name")
            arg_label = arg_name if isinstance(arg_name, str) else ""
            arg_line = line
            if arg_label:
                arg_line = catalog.entry_line("name", arg_label, 1) or line
            fields.append(
                Field(
                    "prompt",
                    prompt.name,
                    f"{base}/arguments/{arg_index}/name",
                    "name",
                    argument.get("name", _MISSING),
                    arg_line,
                    argument=arg_label or None,
                )
            )
            fields.append(
                Field(
                    "prompt",
                    prompt.name,
                    f"{base}/arguments/{arg_index}/description",
                    "argument",
                    argument.get("description", _MISSING),
                    arg_line,
                    argument=arg_label or None,
                )
            )
    return fields


def _emit(
    rule: Rule,
    field_or_none: Field | None,
    message: str,
    *,
    kind: str,
    name: str,
    pointer: str,
    argument: str | None = None,
    line: int | None = None,
    severity: str | None = None,
) -> Finding:
    if field_or_none is not None:
        kind = field_or_none.kind
        name = field_or_none.name
        pointer = field_or_none.pointer
        argument = field_or_none.argument
        line = field_or_none.line
    return Finding(
        rule_id=rule.id,
        severity=severity or rule.severity,
        message=message,
        fix=rule.fix,
        kind=kind,
        name=name,
        pointer=pointer,
        argument=argument,
        line=line,
    )


def _from_field(rule: Rule, field: Field, message: str, *, severity: str | None = None) -> Finding:
    return _emit(
        rule,
        field,
        message,
        kind=field.kind,
        name=field.name,
        pointer=field.pointer,
        severity=severity,
    )


DESCRIPTION_EMPTY = Rule(
    "description-empty",
    "error",
    "Description is missing or empty",
    "Add a description that says what this does, what it reads or changes, and when a model should use it.",
    lambda catalog, config: check_description_empty(catalog, config),
)


def check_description_empty(catalog: Catalog, config: LintConfig) -> list[Finding]:
    del config
    findings: list[Finding] = []
    for field in iter_fields(catalog):
        if field.role not in _LENGTH_ROLES:
            continue
        text = field.text
        if text is _MISSING:
            if field.role == "instructions":
                continue
            findings.append(_from_field(DESCRIPTION_EMPTY, field, "Description is missing."))
            continue
        if text is None or (isinstance(text, str) and not _visible(text).strip()):
            findings.append(_from_field(DESCRIPTION_EMPTY, field, "Description is empty."))
            continue
        if not isinstance(text, str):
            findings.append(
                _from_field(DESCRIPTION_EMPTY, field, "Description is not a string.")
            )
    return findings


DESCRIPTION_TOO_SHORT = Rule(
    "description-too-short",
    "warning",
    "Description is shorter than the minimum length",
    "Expand the description so a model can choose this without guessing. Name the inputs and the result.",
    lambda catalog, config: check_description_too_short(catalog, config),
)


def check_description_too_short(catalog: Catalog, config: LintConfig) -> list[Finding]:
    if config.min_description_chars <= 0:
        return []
    findings: list[Finding] = []
    minimum = config.min_description_chars
    for field in iter_fields(catalog):
        if field.role not in _LENGTH_ROLES or not isinstance(field.text, str):
            continue
        visible = _visible(field.text).strip()
        if not visible or len(visible) >= minimum:
            continue
        findings.append(
            _from_field(
                DESCRIPTION_TOO_SHORT,
                field,
                f"Description is {len(visible)} characters; the minimum is {minimum}.",
            )
        )
    return findings


DESCRIPTION_TOO_LONG = Rule(
    "description-too-long",
    "warning",
    "Description is longer than the token limit",
    "Shorten the description. Put long reference material in a resource, not in the tool list that is sent on every turn.",
    lambda catalog, config: check_description_too_long(catalog, config),
)


def check_description_too_long(catalog: Catalog, config: LintConfig) -> list[Finding]:
    if config.max_description_tokens <= 0:
        return []
    findings: list[Finding] = []
    limit = config.max_description_tokens
    for field in iter_fields(catalog):
        if field.role not in _LENGTH_ROLES or not isinstance(field.text, str):
            continue
        tokens = estimate_tokens(field.text)
        if tokens > limit:
            findings.append(
                _from_field(
                    DESCRIPTION_TOO_LONG,
                    field,
                    f"Description is about {tokens} tokens, over the limit of {limit}.",
                )
            )
    return findings


DESCRIPTION_INJECTION = Rule(
    "description-injection",
    "error",
    "Description contains a prompt-injection phrase",
    "Remove instructions aimed at the model. Descriptions should describe the tool, not tell the model to ignore its rules or reveal its prompt.",
    lambda catalog, config: check_description_injection(catalog, config),
)


def check_description_injection(catalog: Catalog, config: LintConfig) -> list[Finding]:
    del config
    findings: list[Finding] = []
    for field in iter_fields(catalog):
        if not isinstance(field.text, str):
            continue
        match = _INJECTION.search(_normalize(field.text))
        if match is None:
            continue
        findings.append(
            _from_field(
                DESCRIPTION_INJECTION,
                field,
                f"Text contains a prompt-injection phrase: {match.group(0)!r}.",
            )
        )
    return findings


DESCRIPTION_HIDDEN = Rule(
    "description-hidden-unicode",
    "error",
    "Description contains hidden or zero-width Unicode",
    "Remove zero-width and bidi-override characters. They do not render, so a reviewer can miss text that the model still sees. Emoji that rely on a zero-width joiner are flagged as well.",
    lambda catalog, config: check_description_hidden(catalog, config),
)


def check_description_hidden(catalog: Catalog, config: LintConfig) -> list[Finding]:
    del config
    findings: list[Finding] = []
    for field in iter_fields(catalog):
        if not isinstance(field.text, str):
            continue
        points: list[int] = []
        for char in field.text:
            codepoint = ord(char)
            if _is_hidden(codepoint) and codepoint not in points:
                points.append(codepoint)
        if not points:
            continue
        shown = ", ".join(f"U+{codepoint:04X}" for codepoint in points[:8])
        extra = "" if len(points) <= 8 else f" (+{len(points) - 8} more)"
        findings.append(
            _from_field(
                DESCRIPTION_HIDDEN,
                field,
                f"Text contains hidden Unicode: {shown}{extra}.",
            )
        )
    return findings


SCHEMA_NO_TYPE = Rule(
    "schema-no-type",
    "warning",
    "inputSchema is missing or is not type object",
    'Set inputSchema.type to "object". MCP tool arguments are a single object, even when the tool takes no arguments.',
    lambda catalog, config: check_schema_no_type(catalog, config),
)


def check_schema_no_type(catalog: Catalog, config: LintConfig) -> list[Finding]:
    del config
    findings: list[Finding] = []
    for tool in catalog.tools:
        schema = tool.raw.get("inputSchema", _MISSING)
        pointer = f"/tools/{tool.index}/inputSchema"
        line = _tool_line(catalog, tool.index)
        if schema is _MISSING or schema is None:
            message = "inputSchema is missing."
        elif not isinstance(schema, dict):
            message = "inputSchema is not an object."
        elif "type" not in schema:
            message = 'inputSchema has no type. MCP requires "object".'
        elif schema.get("type") != "object":
            message = f'inputSchema.type is {schema.get("type")!r}. MCP requires "object".'
        else:
            continue
        findings.append(
            Finding(
                SCHEMA_NO_TYPE.id,
                SCHEMA_NO_TYPE.severity,
                message,
                SCHEMA_NO_TYPE.fix,
                "tool",
                tool.name,
                pointer,
                line=line,
            )
        )
    return findings


SCHEMA_NO_PROPERTIES = Rule(
    "schema-no-properties",
    "warning",
    "inputSchema declares no properties",
    "Declare each argument under properties. If the tool takes none, set properties to {} and additionalProperties to false.",
    lambda catalog, config: check_schema_no_properties(catalog, config),
)


def check_schema_no_properties(catalog: Catalog, config: LintConfig) -> list[Finding]:
    del config
    findings: list[Finding] = []
    for tool in catalog.tools:
        schema = tool.raw.get("inputSchema", _MISSING)
        if not isinstance(schema, dict):
            continue
        # A schema whose type is not object is reported by schema-no-type.
        if "type" in schema and schema.get("type") != "object":
            continue
        props = schema.get("properties", _MISSING)
        closed_empty = props == {} and schema.get("additionalProperties") is False
        if closed_empty:
            continue
        if props is _MISSING or props is None or props == {}:
            message = "inputSchema declares no properties, so every argument is unconstrained."
        elif not isinstance(props, dict):
            message = "inputSchema.properties is not an object."
        else:
            continue
        findings.append(
            Finding(
                SCHEMA_NO_PROPERTIES.id,
                SCHEMA_NO_PROPERTIES.severity,
                message,
                SCHEMA_NO_PROPERTIES.fix,
                "tool",
                tool.name,
                f"/tools/{tool.index}/inputSchema",
                line=_tool_line(catalog, tool.index),
            )
        )
    return findings


SCHEMA_UNTYPED = Rule(
    "schema-untyped-property",
    "warning",
    "An input property has no type",
    "Give this property a JSON Schema type, enum, const, or $ref so callers know what to send.",
    lambda catalog, config: check_schema_untyped(catalog, config),
)


def _is_typed(schema: Any) -> bool:
    return isinstance(schema, dict) and any(key in schema for key in _SCHEMA_TYPE_KEYS)


def check_schema_untyped(catalog: Catalog, config: LintConfig) -> list[Finding]:
    del config
    findings: list[Finding] = []

    def walk(props: dict[str, Any], pointer: str, tool_name: str, line: int | None) -> None:
        for key, sub in props.items():
            sub_pointer = f"{pointer}/{_pointer_token(str(key))}"
            if not _is_typed(sub):
                findings.append(
                    Finding(
                        SCHEMA_UNTYPED.id,
                        SCHEMA_UNTYPED.severity,
                        f"Property {key!r} has no type.",
                        SCHEMA_UNTYPED.fix,
                        "tool",
                        tool_name,
                        sub_pointer,
                        line=line,
                    )
                )
                continue
            if isinstance(sub, dict) and isinstance(sub.get("properties"), dict):
                walk(sub["properties"], f"{sub_pointer}/properties", tool_name, line)

    for tool in catalog.tools:
        schema = tool.raw.get("inputSchema")
        if not isinstance(schema, dict) or not isinstance(schema.get("properties"), dict):
            continue
        walk(
            schema["properties"],
            f"/tools/{tool.index}/inputSchema/properties",
            tool.name,
            _tool_line(catalog, tool.index),
        )
    return findings


SCHEMA_ADDITIONAL = Rule(
    "schema-additional-properties",
    "warning",
    "additionalProperties is true",
    "Set additionalProperties to false unless unknown fields are part of the contract, and then describe those fields with a schema instead of true.",
    lambda catalog, config: check_schema_additional(catalog, config),
)


def check_schema_additional(catalog: Catalog, config: LintConfig) -> list[Finding]:
    del config
    findings: list[Finding] = []

    def walk(schema: dict[str, Any], pointer: str, tool_name: str, line: int | None) -> None:
        if schema.get("additionalProperties") is True:
            findings.append(
                Finding(
                    SCHEMA_ADDITIONAL.id,
                    SCHEMA_ADDITIONAL.severity,
                    "additionalProperties is true, so undeclared fields are accepted.",
                    SCHEMA_ADDITIONAL.fix,
                    "tool",
                    tool_name,
                    pointer,
                    line=line,
                )
            )
        props = schema.get("properties")
        if isinstance(props, dict):
            for key, sub in props.items():
                if isinstance(sub, dict):
                    walk(
                        sub,
                        f"{pointer}/properties/{_pointer_token(str(key))}",
                        tool_name,
                        line,
                    )
        extra = schema.get("additionalProperties")
        if isinstance(extra, dict):
            walk(extra, pointer + "/additionalProperties", tool_name, line)

    for tool in catalog.tools:
        schema = tool.raw.get("inputSchema")
        if isinstance(schema, dict):
            walk(
                schema,
                f"/tools/{tool.index}/inputSchema",
                tool.name,
                _tool_line(catalog, tool.index),
            )
    return findings


NAME_INVALID = Rule(
    "name-invalid",
    "error",
    "Name is empty or outside [A-Za-z0-9_-]{1,64}",
    "Use 1-64 characters from [A-Za-z0-9_-]. Put spaces and punctuation in the title, not the name.",
    lambda catalog, config: check_name_invalid(catalog, config),
)


def _invalid_name_message(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return "Name is missing or empty."
    if _NAME_RE.fullmatch(value):
        return None
    if len(value) > 64:
        return f"Name is {len(value)} characters; the maximum is 64."
    return f"Name {value!r} is not in [A-Za-z0-9_-]."


def check_name_invalid(catalog: Catalog, config: LintConfig) -> list[Finding]:
    del config
    findings: list[Finding] = []
    for tool in catalog.tools:
        message = _invalid_name_message(tool.raw.get("name", _MISSING))
        if message:
            findings.append(
                Finding(
                    NAME_INVALID.id,
                    NAME_INVALID.severity,
                    message,
                    NAME_INVALID.fix,
                    "tool",
                    tool.name,
                    f"/tools/{tool.index}/name",
                    line=_tool_line(catalog, tool.index),
                )
            )
    for prompt in catalog.prompts:
        message = _invalid_name_message(prompt.raw.get("name", _MISSING))
        if message:
            findings.append(
                Finding(
                    NAME_INVALID.id,
                    NAME_INVALID.severity,
                    message,
                    NAME_INVALID.fix,
                    "prompt",
                    prompt.name,
                    f"/prompts/{prompt.index}/name",
                    line=_prompt_line(catalog, prompt.index),
                )
            )
        for arg_index, argument in enumerate(prompt.arguments):
            arg_name = argument.get("name")
            message = _invalid_name_message(argument.get("name", _MISSING))
            if not message:
                continue
            label = arg_name if isinstance(arg_name, str) and arg_name else "?"
            findings.append(
                Finding(
                    NAME_INVALID.id,
                    NAME_INVALID.severity,
                    message,
                    NAME_INVALID.fix,
                    "prompt",
                    prompt.name,
                    f"/prompts/{prompt.index}/arguments/{arg_index}/name",
                    argument=label if label != "?" else None,
                    line=_prompt_line(catalog, prompt.index),
                )
            )
    for resource in catalog.resources:
        uri = resource.raw.get("uri", _MISSING)
        bad = (
            uri is _MISSING
            or not isinstance(uri, str)
            or not uri.strip()
            or any(char.isspace() or ord(char) < 32 for char in uri)
        )
        if bad:
            findings.append(
                Finding(
                    NAME_INVALID.id,
                    NAME_INVALID.severity,
                    "Resource URI is missing, blank, or contains whitespace.",
                    "Give the resource a URI without spaces. The display name can contain spaces; the URI is the identifier.",
                    "resource",
                    resource.uri or resource.name,
                    f"/resources/{resource.index}/uri",
                    line=_resource_line(catalog, resource.index),
                )
            )
    return findings


NAME_DUPLICATE = Rule(
    "name-duplicate",
    "error",
    "Name or resource URI is duplicated",
    "Rename one of the entries. Names are how the model chooses a tool, and duplicates make the choice ambiguous.",
    lambda catalog, config: check_name_duplicate(catalog, config),
)


def _duplicate_findings(
    entries: list[tuple[str, str, str, int | None]],
    *,
    noun: str,
) -> list[Finding]:
    """``entries`` is (name, pointer, display, line) in catalog order."""

    groups: dict[str, list[tuple[str, str, str, int | None]]] = defaultdict(list)
    for entry in entries:
        groups[entry[0].casefold()].append(entry)
    findings: list[Finding] = []
    for group in groups.values():
        if len(group) < 2:
            continue
        distinct = list(dict.fromkeys(item[0] for item in group))
        target = group[1]
        if len(distinct) == 1:
            message = f"{noun} {distinct[0]!r} is used {len(group)} times."
            severity = NAME_DUPLICATE.severity
        else:
            shown = " and ".join(repr(name) for name in distinct)
            message = f"{noun}s {shown} differ only by case."
            severity = "warning"
        findings.append(
            Finding(
                NAME_DUPLICATE.id,
                severity,
                message,
                NAME_DUPLICATE.fix,
                target[2],
                target[0],
                target[1],
                line=target[3],
            )
        )
    return findings


def check_name_duplicate(catalog: Catalog, config: LintConfig) -> list[Finding]:
    del config
    findings: list[Finding] = []
    findings.extend(
        _duplicate_findings(
            [
                (
                    tool.name,
                    f"/tools/{tool.index}/name",
                    "tool",
                    _tool_line(catalog, tool.index),
                )
                for tool in catalog.tools
                if tool.name
            ],
            noun="Name",
        )
    )
    findings.extend(
        _duplicate_findings(
            [
                (
                    prompt.name,
                    f"/prompts/{prompt.index}/name",
                    "prompt",
                    _prompt_line(catalog, prompt.index),
                )
                for prompt in catalog.prompts
                if prompt.name
            ],
            noun="Name",
        )
    )
    findings.extend(
        _duplicate_findings(
            [
                (
                    resource.uri,
                    f"/resources/{resource.index}/uri",
                    "resource",
                    _resource_line(catalog, resource.index),
                )
                for resource in catalog.resources
                if resource.uri
            ],
            noun="Resource URI",
        )
    )
    for prompt in catalog.prompts:
        findings.extend(
            _duplicate_findings(
                [
                    (
                        argument.get("name") or "",
                        f"/prompts/{prompt.index}/arguments/{index}/name",
                        "prompt",
                        _prompt_line(catalog, prompt.index),
                    )
                    for index, argument in enumerate(prompt.arguments)
                    if isinstance(argument.get("name"), str) and argument.get("name")
                ],
                noun="Argument name",
            )
        )
    # Argument duplicate findings need the prompt name and the argument label.
    # _duplicate_findings stores the duplicated argument name in Finding.name
    # and kind "prompt". Rewrite those so the location names the prompt.
    rewritten: list[Finding] = []
    for finding in findings:
        if finding.message.startswith("Argument name") or finding.message.startswith(
            "Argument names"
        ):
            prompt_index = int(finding.pointer.split("/")[2])
            prompt = catalog.prompts[prompt_index]
            rewritten.append(
                Finding(
                    finding.rule_id,
                    finding.severity,
                    finding.message,
                    finding.fix,
                    "prompt",
                    prompt.name,
                    finding.pointer,
                    argument=finding.name,
                    line=finding.line,
                )
            )
        else:
            rewritten.append(finding)
    return rewritten


def looks_destructive(name: str, description: str | None) -> str | None:
    """Return the shell/exec/delete term that made this tool look destructive."""

    for token in re.split(r"[^A-Za-z0-9]+", name.lower()):
        if token in _DESTRUCTIVE_NAME_TOKENS:
            return token
    if description:
        match = _DESTRUCTIVE_DESCRIPTION.search(description)
        if match:
            return match.group(0).lower()
    return None


ANNOTATION_MISSING = Rule(
    "annotation-destructive-missing",
    "warning",
    "Destructive tool has no destructiveHint",
    "Set annotations.destructiveHint to true so clients can ask a person before running a shell, exec, or delete tool. The spec default is true, but an explicit hint is what reviewers can check.",
    lambda catalog, config: check_annotation_missing(catalog, config),
)

ANNOTATION_MISMATCH = Rule(
    "annotation-destructive-mismatch",
    "error",
    "Destructive tool is annotated as safe",
    "This tool looks destructive, but the annotation says it is not. Set destructiveHint to true and drop readOnlyHint, or rename the tool so the name matches the hint.",
    lambda catalog, config: check_annotation_mismatch(catalog, config),
)


def _destructive_tools(
    catalog: Catalog,
) -> list[tuple[Any, str]]:
    found: list[tuple[Any, str]] = []
    for tool in catalog.tools:
        description = tool.raw.get("description")
        text = description if isinstance(description, str) else None
        term = looks_destructive(tool.name, text)
        if term:
            found.append((tool, term))
    return found


def check_annotation_missing(catalog: Catalog, config: LintConfig) -> list[Finding]:
    del config
    findings: list[Finding] = []
    for tool, term in _destructive_tools(catalog):
        annotations = tool.raw.get("annotations")
        if not isinstance(annotations, dict):
            annotations = {}
        if annotations.get("readOnlyHint") is True:
            continue
        if "destructiveHint" in annotations:
            continue
        findings.append(
            Finding(
                ANNOTATION_MISSING.id,
                ANNOTATION_MISSING.severity,
                f"Tool looks destructive ({term}) but annotations.destructiveHint is not set.",
                ANNOTATION_MISSING.fix,
                "tool",
                tool.name,
                f"/tools/{tool.index}/annotations/destructiveHint",
                line=_tool_line(catalog, tool.index),
            )
        )
    return findings


def check_annotation_mismatch(catalog: Catalog, config: LintConfig) -> list[Finding]:
    del config
    findings: list[Finding] = []
    for tool, term in _destructive_tools(catalog):
        annotations = tool.raw.get("annotations")
        if not isinstance(annotations, dict):
            annotations = {}
        readonly = annotations.get("readOnlyHint") is True
        hint_present = "destructiveHint" in annotations
        hint_value = annotations.get("destructiveHint")
        if readonly:
            message = (
                f"Tool looks destructive ({term}) but annotations.readOnlyHint is true."
            )
            pointer = f"/tools/{tool.index}/annotations/readOnlyHint"
        elif hint_present and hint_value is not True:
            message = (
                f"Tool looks destructive ({term}) but annotations.destructiveHint is not true."
            )
            pointer = f"/tools/{tool.index}/annotations/destructiveHint"
        else:
            continue
        findings.append(
            Finding(
                ANNOTATION_MISMATCH.id,
                ANNOTATION_MISMATCH.severity,
                message,
                ANNOTATION_MISMATCH.fix,
                "tool",
                tool.name,
                pointer,
                line=_tool_line(catalog, tool.index),
            )
        )
    return findings


CONTEXT_BUDGET = Rule(
    "context-budget",
    "warning",
    "Catalog exceeds the context token budget",
    "Shorten descriptions or split the server. Every token in this catalog is added to the model context when the tools are listed.",
    lambda catalog, config: check_context_budget(catalog, config),
)


def check_context_budget(catalog: Catalog, config: LintConfig) -> list[Finding]:
    if config.max_context_tokens <= 0:
        return []
    total, items = catalog_tokens(catalog)
    if total <= config.max_context_tokens or not items:
        return []
    largest = max(items, key=lambda item: item.tokens)
    return [
        Finding(
            CONTEXT_BUDGET.id,
            CONTEXT_BUDGET.severity,
            (
                f"Catalog adds about {total} tokens, over the budget of "
                f"{config.max_context_tokens}. Largest is {largest.kind} "
                f"{largest.name!r} at about {largest.tokens} tokens."
            ),
            CONTEXT_BUDGET.fix,
            "catalog",
            catalog.server_name or "catalog",
            "",
        )
    ]


# Stable order for `mcplint rules` and for SARIF rule metadata.
RULES: tuple[Rule, ...] = (
    DESCRIPTION_EMPTY,
    DESCRIPTION_TOO_SHORT,
    DESCRIPTION_TOO_LONG,
    DESCRIPTION_INJECTION,
    DESCRIPTION_HIDDEN,
    SCHEMA_NO_TYPE,
    SCHEMA_NO_PROPERTIES,
    SCHEMA_UNTYPED,
    SCHEMA_ADDITIONAL,
    NAME_INVALID,
    NAME_DUPLICATE,
    ANNOTATION_MISSING,
    ANNOTATION_MISMATCH,
    CONTEXT_BUDGET,
)

RULES_BY_ID: dict[str, Rule] = {rule.id: rule for rule in RULES}
