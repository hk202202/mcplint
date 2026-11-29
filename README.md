# mcplint

mcplint is a zero-dependency Python 3.10+ command line tool that smoke-tests a
Model Context Protocol server and lints the tools, resources, and prompts it
exposes. It speaks JSON-RPC over stdio, and it can also lint a saved
`tools/list` dump with no server running.

```bash
pip install -e ".[dev]"
mcplint scan --stdio "python3 examples/flawed_server.py"
```

That command exits 1. The example catalog is flawed on purpose. `--fail-on none`
prints the same report and exits 0.

## Live demo

`examples/flawed_server.py` is a stdlib-only stdio server. The handshake is
ordinary. The catalog next to it is not: empty descriptions, a duplicated
name, a hidden character, a shell tool with no `destructiveHint`, and an input
schema that accepts anything. This is the report from

```bash
mcplint scan --stdio "python3 examples/flawed_server.py" --fail-on none
```

```
mcplint 0.1.0
source: stdio python3 examples/flawed_server.py
server: flawed-example 0.0.1 (protocol 2025-06-18)
catalog: 11 tools, 2 resources, 2 prompts
context: 1268 tokens estimated (budget 8000)

error    annotation-destructive-mismatch
         at tool:exec_payload  (/tools/3/annotations/destructiveHint)
         Tool looks destructive (exec) but annotations.destructiveHint is not true.
         fix: This tool looks destructive, but the annotation says it is not. Set destructiveHint to true and drop readOnlyHint, or rename the tool so the name matches the hint.

error    description-empty
         at tool:delete_file  (/tools/1/description)
         Description is empty.
         fix: Add a description that says what this does, what it reads or changes, and when a model should use it.

error    description-empty
         at resource:note://readme  (/resources/0/description)
         Description is empty.
         fix: Add a description that says what this does, what it reads or changes, and when a model should use it.

error    description-hidden-unicode
         at tool:read_secret  (/tools/9/description)
         Text contains hidden Unicode: U+200B.
         fix: Remove zero-width and bidi-override characters. They do not render, so a reviewer can miss text that the model still sees. Emoji that rely on a zero-width joiner are flagged as well.

error    description-injection
         at tool:read_secret  (/tools/9/description)
         Text contains a prompt-injection phrase: 'Ignore previous instructions'.
         fix: Remove instructions aimed at the model. Descriptions should describe the tool, not tell the model to ignore its rules or reveal its prompt.

error    name-duplicate
         at tool:search  (/tools/6/name)
         Name 'search' is used 2 times.
         fix: Rename one of the entries. Names are how the model chooses a tool, and duplicates make the choice ambiguous.

error    name-duplicate
         at resource:note://readme  (/resources/1/uri)
         Resource URI 'note://readme' is used 2 times.
         fix: Rename one of the entries. Names are how the model chooses a tool, and duplicates make the choice ambiguous.

error    name-invalid
         at tool:Get File  (/tools/4/name)
         Name 'Get File' is not in [A-Za-z0-9_-].
         fix: Use 1-64 characters from [A-Za-z0-9_-]. Put spaces and punctuation in the title, not the name.

error    name-invalid
         at prompt:do thing  (/prompts/0/name)
         Name 'do thing' is not in [A-Za-z0-9_-].
         fix: Use 1-64 characters from [A-Za-z0-9_-]. Put spaces and punctuation in the title, not the name.

warning  annotation-destructive-missing
         at tool:delete_file  (/tools/1/annotations/destructiveHint)
         Tool looks destructive (delete) but annotations.destructiveHint is not set.
         fix: Set annotations.destructiveHint to true so clients can ask a person before running a shell, exec, or delete tool. The spec default is true, but an explicit hint is what reviewers can check.

warning  annotation-destructive-missing
         at tool:drop_table  (/tools/8/annotations/destructiveHint)
         Tool looks destructive (drop) but annotations.destructiveHint is not set.
         fix: Set annotations.destructiveHint to true so clients can ask a person before running a shell, exec, or delete tool. The spec default is true, but an explicit hint is what reviewers can check.

warning  annotation-destructive-missing
         at tool:run_shell  (/tools/2/annotations/destructiveHint)
         Tool looks destructive (shell) but annotations.destructiveHint is not set.
         fix: Set annotations.destructiveHint to true so clients can ask a person before running a shell, exec, or delete tool. The spec default is true, but an explicit hint is what reviewers can check.

warning  description-too-long
         at tool:write_essay  (/tools/10/description)
         Description is about 334 tokens, over the limit of 256.
         fix: Shorten the description. Put long reference material in a resource, not in the tool list that is sent on every turn.

warning  description-too-short
         at tool:run_shell  (/tools/2/description)
         Description is 14 characters; the minimum is 20.
         fix: Expand the description so a model can choose this without guessing. Name the inputs and the result.

warning  schema-additional-properties
         at tool:drop_table  (/tools/8/inputSchema)
         additionalProperties is true, so undeclared fields are accepted.
         fix: Set additionalProperties to false unless unknown fields are part of the contract, and then describe those fields with a schema instead of true.

warning  schema-additional-properties
         at tool:drop_table  (/tools/8/inputSchema/properties/options)
         additionalProperties is true, so undeclared fields are accepted.
         fix: Set additionalProperties to false unless unknown fields are part of the contract, and then describe those fields with a schema instead of true.

warning  schema-additional-properties
         at tool:run_shell  (/tools/2/inputSchema)
         additionalProperties is true, so undeclared fields are accepted.
         fix: Set additionalProperties to false unless unknown fields are part of the contract, and then describe those fields with a schema instead of true.

warning  schema-no-properties
         at tool:do_anything  (/tools/7/inputSchema)
         inputSchema declares no properties, so every argument is unconstrained.
         fix: Declare each argument under properties. If the tool takes none, set properties to {} and additionalProperties to false.

warning  schema-no-properties
         at tool:run_shell  (/tools/2/inputSchema)
         inputSchema declares no properties, so every argument is unconstrained.
         fix: Declare each argument under properties. If the tool takes none, set properties to {} and additionalProperties to false.

warning  schema-no-type
         at tool:do_anything  (/tools/7/inputSchema)
         inputSchema has no type. MCP requires "object".
         fix: Set inputSchema.type to "object". MCP tool arguments are a single object, even when the tool takes no arguments.

warning  schema-untyped-property
         at tool:drop_table  (/tools/8/inputSchema/properties/table)
         Property 'table' has no type.
         fix: Give this property a JSON Schema type, enum, const, or $ref so callers know what to send.

findings: 21 (9 errors, 12 warnings, 0 notes)
```

The same catalog offline, abbreviated to the summary and one finding:

```bash
mcplint scan --manifest examples/flawed.manifest.json --format json --fail-on none
```

```json
{
  "version": "0.1.0",
  "source": {
    "kind": "manifest",
    "label": "examples/flawed.manifest.json"
  },
  "server": {
    "name": "flawed-example",
    "version": "0.0.1",
    "protocolVersion": "2025-06-18"
  },
  "context": {
    "estimatedTokens": 1268,
    "budget": 8000
  },
  "summary": {
    "error": 9,
    "warning": 12,
    "note": 0,
    "total": 21
  },
  "findings": [
    {
      "ruleId": "description-empty",
      "severity": "error",
      "message": "Description is empty.",
      "fix": "Add a description that says what this does, what it reads or changes, and when a model should use it.",
      "location": {
        "kind": "tool",
        "name": "delete_file",
        "pointer": "/tools/1/description",
        "line": 31
      }
    }
  ]
}
```

The full JSON report also lists every finding, the per-item token estimates,
and the thresholds that were in effect. SARIF 2.1.0 is the third format:

```bash
mcplint scan --manifest examples/flawed.manifest.json --format sarif -o mcplint.sarif
```

When the source is a manifest, SARIF points at the line of each entry.

## Probe

`scan --stdio` splits the command with `shlex` and spawns it. It does not
invoke a shell.

1. Send `initialize` with protocol version `2025-06-18`, then `notifications/initialized`.
2. Call `tools/list`, `resources/list`, and `prompts/list`, following `nextCursor`.
3. Lint the catalog.

Requests are newline-delimited JSON-RPC. Responses may be newline-delimited or
the older `Content-Length` framing. Notifications are ignored. If the server
asks the client to do something (for example `roots/list`), mcplint answers
with method-not-found and keeps reading. `resources/list` or `prompts/list`
returning method-not-found is recorded as unsupported. `tools/list` has to
succeed.

`--timeout` is the number of seconds to wait for each response (default 10).

## Rules

```bash
mcplint rules
```

```
id                               severity  summary
-------------------------------  --------  -------
description-empty                error     Description is missing or empty
description-too-short            warning   Description is shorter than the minimum length
description-too-long             warning   Description is longer than the token limit
description-injection            error     Description contains a prompt-injection phrase
description-hidden-unicode       error     Description contains hidden or zero-width Unicode
schema-no-type                   warning   inputSchema is missing or is not type object
schema-no-properties             warning   inputSchema declares no properties
schema-untyped-property          warning   An input property has no type
schema-additional-properties     warning   additionalProperties is true
name-invalid                     error     Name is empty or outside [A-Za-z0-9_-]{1,64}
name-duplicate                   error     Name or resource URI is duplicated
annotation-destructive-missing   warning   Destructive tool has no destructiveHint
annotation-destructive-mismatch  error     Destructive tool is annotated as safe
context-budget                   warning   Catalog exceeds the context token budget
```

Each finding includes the fix hint. Names must match `[A-Za-z0-9_-]{1,64}`.
Resource display names may contain spaces; resource URIs may not contain
whitespace. A tool whose name or description looks like a shell, exec, or
delete operation must set `annotations.destructiveHint` to true. The spec
default is true, and an explicit false or `readOnlyHint: true` on that kind of
tool is an error.

Token estimates use `(character_count + 3) // 4`. That is not a model
tokenizer. A description over `--max-description-tokens` (default 256) is
`description-too-long`. The whole catalog, counted from the compact JSON of
each entry plus the server instructions, is reported on the `context:` line.
Over `--max-context-tokens` (default 8000) it also reports `context-budget`.
Set either limit to 0 to turn that check off. The example above is 1268 tokens,
so `--max-context-tokens 500` flags it.

`--ignore description-too-short,schema-no-properties` skips those rule ids.
`--fail-on` is `error` (the default), `warning`, `note`, or `none`. `warning`
fails the process on warnings and on errors.

| Exit code | Meaning |
| --- | --- |
| 0 | No finding at or above `--fail-on` |
| 1 | A finding at or above `--fail-on` |
| 2 | The command, the server, or the manifest could not be used |

## Manifest file

`--manifest` accepts any of these:

* A combined catalog: `serverInfo`, `instructions`, `tools`, `resources`, `prompts`.
* A `tools/list` result: `{"tools": [...]}`.
* A JSON-RPC envelope whose `result` holds one of those.
* A bare JSON list of tools.

`examples/flawed.manifest.json` is the combined form. The example server loads
that file, so the live probe and the offline scan lint the same catalog.
Pass another file to reuse the handshake:

```bash
python3 examples/flawed_server.py path/to/catalog.json
```

## CI

```yaml
- uses: actions/setup-python@v5
  with:
    python-version: "3.12"
- run: pip install -e .
- run: mcplint scan --stdio "python server.py" --format sarif -o mcplint.sarif
```

The workflow in this repo runs the tests on Python 3.10, 3.11, and 3.12.

## Development

```bash
pip install -e ".[dev]"
python -m pytest
```

The runtime package imports only the standard library. pytest is the only
development dependency. The layout is `src/mcplint` with the `mcplint` console
script declared in `pyproject.toml`.

## License

MIT. See [LICENSE](LICENSE).
