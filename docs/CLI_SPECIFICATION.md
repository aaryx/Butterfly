# CLI specification

## Global contract

```
butterfly [--path PATH] [--version] COMMAND [options]
```

- `--path` selects the repository root (default `.`). It may appear before the
  command only; per-command paths are not accepted.
- Results go to **stdout**. Diagnostics, progress and errors go to **stderr**.
- Machine-readable output (`--format json|sarif|markdown`) never contains ANSI
  escapes, and colour is disabled when `NO_COLOR` is set or stdout is not a TTY.
- The CLI is non-interactive: it never prompts, never waits on stdin and never
  opens a pager.
- Ctrl+C raises `KeyboardInterrupt`, which the CLI converts to exit code 3 with a
  short message (no traceback unless `BUTTERFLY_DEBUG=1`).
- `BUTTERFLY_DEBUG=1` prints a traceback for internal errors.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Operation succeeded, and any configured policy was satisfied |
| 1 | Policy violation (`FAIL`) |
| 2 | Invalid invocation or invalid configuration |
| 3 | Internal or operational failure (I/O, Git, cache, unexpected exception) |
| 4 | Incomplete analysis prevents a required decision (`UNKNOWN` under strict handling, or `--require-complete` on a `PARTIAL` analysis) |

Exit codes are part of the public contract and are covered by
`tests/test_cli.py::PolicyExitCodes` and `::AnalyzeContract`.

## Commands

### `init`
Creates `.butterfly/config.json`, `.butterfly/policy.json`, `.butterfly/workflows.json`
and `.butterfly/.gitignore` if missing. Never overwrites existing files (prints
`skipped` for each). Exit 0.

### `doctor`
Checks Python version, Git availability and version, repository root, config
validity, policy validity, cache and index presence. Human table or `--format json`.
Exit 0 when no failing check, 3 when a check fails.

### `index`
Analyses the working tree, stores graph + coverage in `.butterfly/index.json`.
Options: `--no-cache`, `--format`, `--output`.

### `status`
Shows index presence/snapshot, cache entries, last-analysis snapshot and status.
Read-only: it does not create the cache file (verified by
`tests/test_cli.py::CacheCommands`).

### `analyze`
The primary command.

```
butterfly analyze [--base REV] [--head REV] [--staged | --working-tree] [--direct]
                  [--no-cache] [--depth N] [--max-findings N]
                  [--scope repository|change]
                  [--format human|json|markdown|sarif] [--output PATH]
                  [--require-complete]
```

Behaviour: select snapshots, build both graphs, compute the change set, compute
impact, evaluate policy, persist `last-analysis.json`, render.

Exit: 0 on success, 1 when policy verdict is `FAIL`, 4 when `--require-complete`
and status is `PARTIAL`, 2 for invalid refs/configuration, 3 for operational
failure.

### `diff`
Prints the semantic change set only (`--format human|json|markdown`). Useful for
reviewing what Butterfly considered a change.

### `impact`
`butterfly impact --symbol "app.services.payments.process_payment"` or
`--file app/services/payments.py`; optional `--depth`, `--max-findings`,
`--format`. Recomputes the graph from the working tree (or `--base`/`--head`) and
lists dependents with evidence. Exit 0 (no policy evaluation).

### `explain`
`butterfly explain IMPACT-0007` reads the persisted analysis and prints the
change, the path, the evidence locations, the rule, the consequence kind and the
limitations. Exit 2 when the id is unknown or no analysis exists (both are usage
errors, not silent successes).

### `graph`
Exports the dependency graph: `--format dot|json`, `--max-nodes N`, optional
`--kinds`. DOT output is capped and states the cap in a comment.

### `coverage`
Prints the coverage document (parse success, resolution rates, unresolved
categories, contract artefacts, limitations) as human text or JSON.

### `tests`
Builds the test selection plan for the selected snapshots: `selected`,
`triggers`, `full_suite_required`, `notes`, `guarantee`. Never claims unselected
tests cannot fail.

### `simulate`
`--patch FILE` applies a unified diff in memory; `--remove-symbol NAME` removes a
symbol from an overlay. Both compare against the merge-base/`--base` tree and
never touch the working tree. Optional `--format`.

### `compare`
`--left patchA --right patchB` reports newly reachable / no longer reachable
consequences, new contracts affected, and changes in uncertainty for each patch.

### `policy`
`butterfly policy check` re-evaluates policy against the persisted analysis.
`--strict` maps `UNKNOWN` to exit 4. `--scope change` evaluates strictness against `limitations.scope.change_status` while preserving global `PARTIAL` visibility.

### `check`
CI entry point: analyze + evaluate policy, exit 1 on `FAIL`, 4 on `UNKNOWN` with
`--strict` or `--require-complete`. `--scope repository|change` selects whether
strict completeness is gated repository-wide (`repository`, default) or only on
change-relevant limitations (`change`). `--format` supports `human|json|markdown|sarif`.

### `report`
Re-renders the last analysis in another format without re-analysing
(`--format`, `--output`). Guarantees identical content to the original rendering
for the same document.

### `cache`
`butterfly cache status` (read-only) and `butterfly cache clear`. Clearing is
scoped to the verified Butterfly cache file inside the repository's `.butterfly`
directory; there is no path taken from configuration and no recursive delete.

### `version`
Prints name, version, adapter version and JSON schema version. `--format json`
for machines.

## Output schema

JSON documents carry:

```json
{"tool": {"name": "butterfly", "version": "0.1.0", "schema_version": 1,
          "adapter_version": "0.1.0"},
 "status": "COMPLETE|PARTIAL",
 "comparison": {...}, "change_set": {...}, "graphs": {...},
 "impact": {...}, "coverage": {...}, "limitations": {...},
 "workflows": [...], "unresolved": [...], "policy": {...}, "tests": {...},
 "files": {...}, "diagnostics": [...]}
```

`schema_version` is bumped on breaking changes; additive keys do not bump it.

## Error message format

```
butterfly: E_INVALID_REF base reference 'main2' does not exist
butterfly: hint: pass --base with an existing commit, tag or branch
```

The code is stable (`E_*`), the message names the offending value, and the hint
states the next action. Errors never include environment variables, file contents
or credentials.

## Compatibility promises

- Adding a command or an option is not a breaking change.
- Removing or renaming an option, changing an exit code, or changing a JSON key
  meaning requires a `schema_version` bump and a CHANGELOG entry.
