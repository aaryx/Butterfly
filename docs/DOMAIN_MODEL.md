# Domain model

Every type below exists in `butterfly/model.py` unless stated otherwise. The
model is the vocabulary of the product: findings, evidence, policies and reports
are all expressed in it.

## Identifiers

| Kind | Form | Scope |
|---|---|---|
| repository | `repository:<name>` | one per snapshot |
| module | `module:<dotted.name>` | global |
| function / method | `function:<dotted.name>`, `method:<Class>.<name>` | module-qualified, path-hash on collision |
| class | `class:<dotted.name>` | module-qualified |
| constant | `constant:<module>.<NAME>` | module-qualified |
| test | `test:<dotted.name>` | module-qualified |
| endpoint | `endpoint:<METHOD> <path>` | global (deduped across files) |
| table | `table:<name>` | global |
| column | `column:<table>.<name>` | global |
| migration | `migration:<path>` | global |
| config key | `config_key:<NAME>` | global |
| env var | `env_var:<NAME>` | global |
| event | `event:<topic>` | global |
| workflow | `workflow:<id>` | global (declared) |
| external | `external:<module-or-url>` | global |

Global namespaces exist because a table, endpoint, topic or configuration key is
the *same* entity no matter which file mentions it; merging them is the whole
point of cross-layer analysis. Code symbols are never merged across modules, and
two definitions that do collide get a path-hash suffix so the graph cannot lie
about identity.

## Node

```text
Node(id, kind: NodeKind, name, qualname, location: Location|None, meta: dict)
```

`meta` carries provenance that is specific to the kind, for example:

- endpoint: `{"framework": "flask", "source": "route_decorator"}`
- table/column: `{"from_sql": true, "declared_in": "migrations/001_init.sql"}`
- config key: `{"declared": true, "declared_in": ".env", "declarations": [...]}`
- workflow: `{"criticality": "critical", "declaration": ".butterfly/workflows.json"}`

## Edge

```text
Edge(src, dst, kind: EdgeKind, method, resolution, confidence, location, note, meta)
```

`id = "src|kind|dst"`. Edge identity deliberately excludes the location, so two
extraction paths reporting the same relationship produce one edge with
`meta.corroborated_by = [...]`.

`resolution` ∈ {`resolved`, `inferred`, `declared`} and `confidence` ∈
{`verified_by_observed_behavior`, `statically_resolved`, `explicitly_declared`,
`heuristically_inferred`, `unresolved`}. Confidence is an evidence grade, never a
probability.

## Snapshot

```text
Snapshot(snapshot_id, label, entries: list[DiscoveredFile], comparison: dict|None)
DiscoveredFile(rel_path, language, classification, size, sha256, reason)
```

`snapshot_id = "snap:" + digest(sorted((path, sha256)))`. `classification` ∈
{`analyzed`, `ignored`, `unsupported`, `missing`, `unreadable`}. Ignored files are
reported with a reason (excluded directory, ignore rule, generated, binary, too
large, symlink not followed).

## Facts (extraction output)

`FileFacts` (in `pyextract.py`) — the only thing the cache stores:

- `module`, `path`, `sha256`, `adapter_version`,
- `imports: ImportFact(module, name, alias, level, lineno)`,
- `functions: FunctionFact(qualname, params, signature_hash, body_hash, decorators, docstring_hash, returns_hash, is_async, is_test, lineno)`,
- `classes: ClassFact(qualname, bases, methods, lineno)`,
- `constants: ConstantFact(name, value_hash, lineno)`,
- `calls: CallFact(parts, enclosing, enclosing_class, local_names, lineno, positional_strings, keywords)`,
- `reads: ReadFact(parts, enclosing, lineno)`,
- `sql: SqlFact(statement, kind, enclosing, lineno)`,
- `env: EnvFact(name, enclosing, lineno)`,
- `decorators: DecoratorFact(parts, args, keywords, enclosing, enclosing_class)`.

Facts are hash-keyed by content, so a cache entry can never be *partially* stale:
either the bytes match or the entry is not used.

## Change

```text
Change(category, entity_id, qualname, kind: NodeKind, snapshot, location,
       detail: dict, semantic: bool, evidence: str)
```

Grouped into a `ChangeSet` with `file_changes`, `counts` and `notes`. `semantic`
is false for changes that cannot alter runtime behaviour by themselves
(comments, formatting, docstrings, alias-only imports).

## Finding

```text
Finding(impact_id, change: Change, affected: Node, path: list[PathEdge],
        depth, severity, consequence_kind, rule, evidence_ids,
        limitations: list[str])
PathEdge(kind, src, dst, location, resolution, confidence)
```

`consequence_kind` ∈ {`confirmed_dependency`, `potential_consequence`,
`unresolved_consequence`}. Severity ∈ {`high`, `medium`, `low`, `info`,
`unknown`} and is ordered by `SEVERITY_RANK`; `unknown` ranks above `low` because
an unknown high-impact relationship must not sort below a known trivial one.

## Limitation

```text
Limitation(code, severity: "blocking"|"info", message, count, detail)
```

## Policy

```text
PolicyRule(id, type, verdict, description, params)
RuleResult(rule_id, type, configured_verdict, verdict, triggered, details)
PolicyResult(verdict, triggered, rules, unknown_handling, policy_id, note)
```

`policy_id` is the digest of the effective policy, so a verdict can be tied to
the exact rule set that produced it.

## Unresolved reference

```text
{snapshot, path, line, expression, category, reason, enclosing,
 candidates, effect, blocking}
```

Categories are stable identifiers used by the uncertainty engine:
`dynamic_sql`, `dynamic_api_consumer`, `unresolved_call`, `local_binding`,
`instance_attribute`, `unknown_name`, `unknown_base`, `unresolved_method`,
`ambiguous_method`, `unresolved_import_*`, `attribute_on_non_class`,
`chained_attribute_on_instance`, `unresolved_workflow_member`,
`unresolved_endpoint`, `malformed_sql`.

## Invariants

Enforced in code and tested in `tests/test_graph_algorithms.py`,
`tests/test_resolution.py` and `tests/test_properties.py`:

1. Every edge endpoint exists in the same graph (no dangling edges).
2. One edge per `(src, kind, dst)`; extra reports are corroboration metadata.
3. Every traversal terminates on cyclic graphs.
4. Nodes and edges of two snapshots are never mixed in one graph or finding.
5. Identical inputs produce identical node ids, edge ids, finding ids and order.
6. Disconnected components never acquire edges; a node is reported affected only
   if a traversal actually reaches it.
7. Unresolved references remain unresolved: no node id is fabricated for them.
