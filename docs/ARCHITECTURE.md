# Architecture

## 1. Shape of the system

Butterfly is a single-process, single-binary CLI with no daemon, no network and
no runtime dependency outside the Python standard library. It is a pipeline of
pure-ish stages over immutable snapshots; the only persistent surfaces are a
disposable SQLite cache and a JSON index/last-analysis artefact.

```
CLI (cli.py)
  │  argument parsing, exit codes, rendering selection
  ▼
Engine (engine.py)
  │  snapshot selection, orchestration, persistence, simulation
  ├──────────────► Git (gitutil.py)  read-only plumbing, fixed argv
  ├──────────────► Source (source.py + discovery.py)
  │                   discovery: roots, ignore rules, classification, hashing
  │                   snapshots: worktree | index | committed tree | overlay
  ├──────────────► Extraction (pyextract.py)
  │                   stdlib `ast` → FileFacts (symbols, calls, imports,
  │                   SQL literals, env reads, decorators, constants)
  ├──────────────► Resolution (resolve.py)
  │                   modules, namespaces, imports, bases, endpoints, SQL,
  │                   configuration, events, workflows → Graph + unresolved
  ├──────────────► Differencing (semdiff.py)
  │                   old/new graph + facts → typed ChangeSet
  ├──────────────► Impact (impact.py)
  │                   ChangeSet × graphs × rules → Findings + evidence paths
  ├──────────────► Uncertainty (uncertainty.py)
  │                   unresolved + coverage + budgets → Limitations, status
  ├──────────────► Contracts (contracts.py, simulate.py)
  │                   OpenAPI / SQL / config / event cross-layer changes
  ├──────────────► Tests (testimpact.py)
  ├──────────────► Policy (policy.py)
  └──────────────► Report (report.py)
                      human | json | markdown | sarif
```

Module responsibilities are one-way: nothing below the engine imports the CLI,
and no analysis module performs I/O on the user's repository except through
`source.py`/`gitutil.py`.

## 2. Snapshots

A snapshot (`source.Snapshot`) is:

- a stable id derived from the sorted (path, content-hash) pairs,
- an ordered list of `DiscoveredFile` entries with a classification
  (`analyzed`, `ignored`, `unsupported`, `missing`, `unreadable`),
- a content provider (`text(path)` → bytes decoded with diagnostics).

Snapshot sources:

| Source | Function | Notes |
|---|---|---|
| filesystem | `fs_snapshot` | applies `.gitignore` semantics, symlink policy, size caps |
| Git index | `index_snapshot` | `git ls-files -s` + `git cat-file --batch` |
| committed tree | `git_snapshot` | `git ls-tree -r -z` + batch blob reads |
| overlay | `overlay_snapshot` | in-memory replacement/removal for simulation |

No snapshot is ever mutated. Simulation builds an overlay on top of a base
snapshot, so the on-disk tree and Git state are untouched by construction.

The two snapshots being compared are independent: `analyze()` receives
`old_snapshot`, `new_snapshot`, `old_graph`, `new_graph` and every finding records
which graph each hop came from.

## 3. Extraction

`pyextract.py` uses the standard library `ast` (not a third-party parser). It
produces `FileFacts`:

- module name and import facts (module, alias, level),
- functions/methods/classes with signature hash, body hash, decorators, params
  with defaults, return annotation, docstring hash,
- constants and module-level bindings,
- call sites with dotted parts, enclosing symbol, enclosing class, local names,
- attribute reads (for `references`),
- string literals passed to SQL-looking calls, and dynamic-SQL markers,
- environment reads (`os.environ[...]`, `os.getenv`, `env[...]` on settings),
- route decorators and HTTP client calls.

Extraction is deliberately syntactic. It never executes anything, and it
preserves the information resolution needs rather than pre-judging it.

## 4. Resolution

`resolve.py` is the semantic core. Order of operations in `build()`:

1. repository node,
2. module nodes,
3. symbol nodes (with path-hash disambiguation on collisions),
4. imports and bindings (module/symbol/external/unresolved),
5. class bases (single inheritance chain + multiple bases),
6. endpoints from decorators and from OpenAPI artefacts,
7. call resolution (framework calls first, then name resolution),
8. attribute reads → `references`,
9. env reads → `env_var` nodes,
10. SQL literals → `table`/`column` nodes and `reads`/`writes`,
11. OpenAPI operations → `endpoint` nodes,
12. configuration files → `config_key` nodes (declarations),
13. `settings.X` declarations → `configures` edges,
14. workflow declarations → `workflow` nodes and `depends_on` edges,
15. `finalize()` (deterministic ordering) and coverage accounting.

Resolution rules are documented in `docs/ANALYSIS_CONTRACT.md`. Anything not
matched by a documented rule becomes an unresolved record with a category and a
reason; it is never guessed.

Namespaces:

- `endpoint:`, `table:`, `column:`, `config_key:`, `env_var:`, `event:`,
  `workflow:`, `external:` are global — the same identifier in two files is the
  same entity (that is what makes cross-layer analysis work).
- Code symbols are module-qualified: `function:pkg.mod.name`. A collision on the
  same qualified name adds a short path hash so two definitions never merge.

## 5. Graph

`model.Graph` is an adjacency-indexed directed multigraph with:

- nodes keyed by canonical id, edges keyed by `src|kind|dst` (deduplicated;
  duplicate reports become `corroborated_by` metadata),
- forward (`_out`) and reverse (`_in`) indexes, both sorted at `finalize()`,
- referential integrity enforced at `add_edge` (a dangling edge is refused and
  recorded as a diagnostic),
- JSON serialisation with a schema version.

Algorithms (`graph.py`): `reverse_bfs`, `forward_bfs`, `strongly_connected_components`
(Tarjan, iterative), `has_cycle`, `reachable` (independent oracle used by tests),
`shortest_path_edges` (parent-pointer path reconstruction), `to_dot`.
All traversals take `max_depth` and `max_nodes` and set `truncated` + reasons
instead of silently returning a partial answer.

## 6. Impact

`impact.analyze()` walks the change set, selects a rule per change category, and
performs a bounded reverse BFS restricted to the rule's edge kinds. Each reached
node becomes a candidate finding with:

- depth, path (edge list), and the change that reached it,
- severity from the rule and the affected entity kind,
- consequence kind: `confirmed_dependency` for resolved edges,
  `potential_consequence` for inferred/declared edges,
  `unresolved_consequence` when only unresolved evidence connects them.

Findings are deduplicated per (affected, change) keeping the shortest path with
the best resolution grade, sorted deterministically and numbered `IMPACT-0001…`.

Containment edges (`defines`, `contains`) are excluded from propagation by
construction; a change inside one function does not mark its module, its
package and its repository as affected.

## 7. Persistence

| Artefact | Path | Content | Disposable? |
|---|---|---|---|
| cache | `.butterfly/cache.sqlite3` | per-file `FileFacts` keyed by content hash + adapter version | yes |
| index | `.butterfly/index.json` | graph + coverage of one snapshot | yes |
| last analysis | `.butterfly/last-analysis.json` | the full report document | yes |
| configuration | `.butterfly/config.json` | user settings | no |
| policy | `.butterfly/policy.json` | user policy | no |
| workflows | `.butterfly/workflows.json` | declared workflows | no |

The cache stores **facts only**. Whole-repository resolution is always recomputed,
which makes "incremental result == full rebuild" a structural property rather than
a property to be tested and hoped for. Corrupt or unreadable caches are discarded
and rebuilt; a cache is never the sole source of repository truth.

`.butterfly/.gitignore` containing `*` is created so analysis never dirties the
user's `git status`.

## 8. Error handling and exit codes

Typed errors (`errors.py`): `UsageError` (2), `ConfigError` (2), `PolicyViolation`
(1), `OperationalError` (3), `IncompleteAnalysis` (4). The CLI catches
`ButterflyError`, prints `butterfly: CODE message` plus an optional hint to
stderr, and returns the code. `BUTTERFLY_DEBUG=1` adds a traceback. Unexpected
exceptions become `E_INTERNAL` with exit 3 — never a silent success.

## 9. Determinism

- No wall-clock, PID or random value reaches an identifier or a report field.
- All iteration that affects output is sorted.
- Paths are normalised to POSIX separators with repository-relative form.
- JSON is emitted with sorted keys; SARIF ordering is by rule then finding id.

Determinism is tested: identical inputs produce byte-identical JSON reports
(`tests/test_cli.py`, `tests/test_properties.py`).

## 10. Why Python and not Rust (decision record)

The suggested stack was Rust. No Rust toolchain is installed in this environment
and installing one is an authorisation boundary, so a Rust implementation could
not have been compiled, tested or benchmarked here — every claim about it would
have been unverifiable. The reference implementation is therefore Python 3.14,
standard library only. Architecturally the design is language-neutral: the
boundaries (snapshot, facts, resolution, graph, differencing, impact, policy,
report) map one-to-one onto crates. See `docs/adr/0001-python-reference-implementation.md`.

## 11. Extension points

- **Language adapters**: implement a fact extractor producing `FileFacts` and a
  resolver contributing to the same graph; declare capabilities explicitly
  (`docs/LANGUAGE_SUPPORT.md`).
- **Contract adapters**: `contracts.py` parsers for additional schema/IDL formats.
- **Policy rules**: add a rule type in `policy.py` plus a test for each verdict.
- **Reporters**: `report.py` renderers consume the same document.
