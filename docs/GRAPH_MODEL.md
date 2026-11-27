# Graph model

## 1. Why a multigraph with typed edges

A dependency graph that only knows "A relates to B" cannot answer change
questions: a change to a function body and a change to a database column must
propagate along different relations. Butterfly therefore stores a directed
multigraph with **edge kinds whose meaning is fixed in one direction**.

## 2. Direction conventions

| Edge kind | Direction | Meaning |
|---|---|---|
| `defines` | container → member | module defines function; class defines method |
| `contains` | container → member | reserved for structural nesting |
| `imports` | importer → imported | module imports module/symbol |
| `calls` | caller → callee | resolved call site |
| `references` | referrer → referent | non-call use (attribute read, constant use) |
| `inherits` | subclass → base | inheritance |
| `reads` | reader → table/column | SQL `SELECT` / `FROM` / `WHERE` use |
| `writes` | writer → table/column | `INSERT` / `UPDATE` / `DELETE` target |
| `publishes` | publisher → event | code publishes an event/topic |
| `subscribes` | consumer → event | code subscribes to an event/topic |
| `exposes_api` | handler → endpoint | handler serves the endpoint |
| `consumes_api` | consumer → endpoint | client calls the endpoint |
| `configures` | reader → config key | code reads a configuration key |
| `tests` | test → tested symbol | test exercises the symbol |
| `depends_on` | workflow → member | declared workflow membership |

Dependency edges always point **dependent → dependency**. Impact therefore walks
edges **backwards** (`in_edges`). Containment edges are the deliberate exception:
they point container → member and are never traversed by impact.

## 3. Propagation semantics

Propagation is per change category, not global. `impact.RULES` maps a change
category to the edge kinds it may cross, a severity and a rationale. Examples:

- `signature_changed` → `calls`, `tests` (callers break on arity/type);
- `column_removed` → `reads`, `writes` (SQL fails at execution);
- `response_field_removed` → `consumes_api` (clients lose a field);
- `config_declaration_removed` → `configures` (code references a key that no
  longer exists);
- `function_body_changed` → `calls`, `tests` with low severity (behaviour may
  differ, but the interface did not).

`imports` and `references` propagate only for symbol-level changes where module
identity is what matters (removal, constant value change).

**Never propagated:** `defines`, `contains`. A body edit inside one function does
not mark the module, package and repository as affected — that is the failure mode
which makes naive graph tools report everything for every change. This is asserted
by tests (`tests/test_impact.py::ContainmentTests`).

## 4. Budgets and truncation

Every traversal takes `max_depth` (default 8) and `max_nodes` (default 2000 for
impact, configurable through `traversal` in `butterfly/config.json`). Reaching a
budget sets `truncated = true` and appends a reason such as
`max_depth 8 reached at function:app.api.checkout`.

Truncated analysis is reported in the summary (`impact.truncated`,
`truncation_reasons`), in `LIMITATIONS` (`TRUNCATED_TRAVERSAL`) and forces
`PARTIAL` status. A truncated result is never presented as complete.

## 5. Cycles

Tarjan's algorithm (iterative, so deep chains cannot exhaust the Python stack)
computes strongly connected components; `has_cycle` answers the cheap question.
BFS keeps a `seen` set, so cycles terminate and each node is reported at its
shortest depth. There is no all-paths enumeration anywhere in the codebase.

## 6. Paths and evidence

Each reached node stores the single edge that discovered it (`parent_edge`).
`shortest_path_edges` reconstructs the path by following that parent pointer from
the affected node back to the changed node and then reverses it, so a finding's
path is exactly a sequence of real edges in the graph, in change → consequence
order. Because only one representative path per node is kept, a graph with
exponentially many paths still produces linear evidence.

## 7. Identity and deduplication

- Node identity is canonical and namespace-scoped (`docs/DOMAIN_MODEL.md`).
- Edge identity is `(src, kind, dst)`; a second extraction path adds
  `meta.corroborated_by` rather than a duplicate edge.
- A dangling edge (endpoint not in the graph) is refused and recorded as
  `W_DANGLING_EDGE`; it cannot silently create a relationship.
- Two nodes with the same id but different kind or location produce
  `W_IDENTITY_COLLISION` and the second is dropped (never merged).

## 8. Snapshot isolation

`Graph` carries `snapshot_id`. Analysis builds one graph per snapshot and keeps
them in separate objects. When a symbol is removed, the old graph supplies its
dependents; the new graph supplies the surviving structure. Findings record the
snapshot of each hop so a report can point at the right revision. Mixing snapshots
is tested against in `tests/test_properties.py`.

## 9. Serialisation

`Graph.to_dict()` emits `{schema_version, snapshot, label, nodes, edges,
diagnostics}` with nodes and edges sorted by id. `Graph.from_dict()` validates
kinds and refuses unknown enum values, so a corrupted or hand-edited index cannot
inject invalid relationship types. The index and the report both carry
`adapter_version` and `schema_version` for compatibility checks.

## 10. Algorithms and complexity

| Operation | Implementation | Cost |
|---|---|---|
| reverse/forward BFS | deque, sorted expansion | O(V + E) bounded by budget |
| SCC | iterative Tarjan | O(V + E) |
| cycle detection | DFS with colouring | O(V + E) |
| path reconstruction | parent pointers | O(depth) |
| DOT export | single pass, node cap | O(V + E) |
| graph diff (simulation) | set difference on edge ids | O(E) |

Measured behaviour is in `docs/PERFORMANCE.md`; no complexity claim there is
unmeasured.
