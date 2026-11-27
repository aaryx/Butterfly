# Algorithm evaluation

For each algorithmic decision: the alternatives, the criterion, the choice, and
the measured or tested evidence.

## 1. Graph storage

| Option | Pros | Cons |
|---|---|---|
| dict-of-dicts adjacency (`Graph`) | no dependency, exact control, dual index, easy canonical serialisation | manual invariants |
| `networkx` | many algorithms | runtime dependency, memory overhead, float-free determinism not guaranteed by default |
| SQLite adjacency tables | persistence for free | every traversal becomes SQL; slower for the budgets involved |
| petgraph (Rust) | fast, mature | no Rust toolchain (ADR 0001) |

**Chosen: dict-of-dicts with forward and reverse indexes, sorted at `finalize()`.**
Evidence: 100 000-node building takes 3.1–12.2 s depending on density; reverse BFS
is 0.03 ms (sparse chain) to 1.59 s (dense, 600 k edges) within one budget-bounded
traversal. Memory peak 141–453 MB for 100 k nodes, dominated by Python object
overhead (see `docs/PERFORMANCE.md`).

## 2. Traversal

| Option | Problem |
|---|---|
| recursive DFS | `RecursionError` on deep chains; unsound on hostile input |
| iterative BFS with `deque` and a `seen` set | the choice |
| all simple paths | exponential; forbidden by the design |
| topological order | undefined on cyclic graphs |

**Chosen: iterative BFS, sorted expansion, `max_depth` + `max_nodes`, truncation
reported.** Determinism is tested by comparing traversal order across runs and
against the `reachable()` oracle in `tests/test_graph_algorithms.py`.

## 3. Path evidence

| Option | Trade-off |
|---|---|
| store every path | exponential memory |
| shortest path via Dijkstra/BFS parents | one representative path, linear memory |
| k-shortest paths | more evidence, more complexity; unclear value |

**Chosen: BFS parent pointers, one representative shortest path per consequence.**
Evidence: every finding's path is validated against real edges (a test reconstructs
each path and asserts each hop exists in the graph with the recorded kind).

## 4. Cycle handling

Tarjan (iterative) + `has_cycle` colouring. Both O(V+E). Evidence: SCC on a
100 000-node ring completes in 1.05 s; the `dependency-cycle` fixture terminates
with identical results across runs (`tests/test_scenarios.py`).

## 5. Impact search

| Option | Trade-off |
|---|---|
| reverse reachability over all edges | over-approximates massively (containment inflation) |
| reverse reachability with a per-change edge-kind filter | the choice |
| data-flow slicing | far more precise, requires a real front end per language |
| machine-learned ranking | uncalibrated, unexplainable, forbidden by the mission's evidence rules |

**Chosen: per-change filtered reverse BFS with a severity rule.** Correctness is
checked against a naive oracle for random graphs
(`tests/test_properties.py::ReachabilityOracleTests`): for every random graph and
change node, the set of nodes reached by the engine's filtered traversal equals the
set reached by a straightforward independent implementation using the same filter.

## 6. Symbol identity

| Option | Trade-off |
|---|---|
| bare name | collides across modules → false edges (rejected; a test asserts two `process_payment` functions do not merge) |
| module-qualified name | correct for normal code |
| module-qualified + path hash on collision | the choice |
| content hash | breaks on any edit; unusable for matching across snapshots |

**Chosen: module-qualified, with a path-hash suffix only on collision**, so ids are
stable across edits and unique when the same name is defined twice.

## 7. Semantic differencing

| Option | Trade-off |
|---|---|
| textual diff | reports formatting as change |
| AST diff (GumTree-style) | best accuracy, needs tree matching, no dependency available |
| normalised structural hashes | cheap, deterministic, covers the required categories |

**Chosen: structural hashes** (signature / body-without-docstring / decorator set /
constant value). Known limitation: it cannot say *what* changed inside a body, only
that it changed; and a rename is a heuristic, not a match.

## 8. Incremental analysis

| Option | Trade-off |
|---|---|
| cache the graph | invalidation bugs are silent wrong answers |
| cache facts by content hash, always re-resolve | the choice |
| no cache | simplest, slower |

**Chosen: facts only.** Measured fixture pipeline: cold 0.560 s, warm 0.344 s,
no-cache 0.410 s. The invariant (incremental == full rebuild) is tested on
randomised edit sequences, not argued.

## 9. Complexity summary

| Stage | Complexity | Bound |
|---|---|---|
| discovery | O(files + bytes hashed) | `max_files`, `max_file_bytes` |
| extraction | O(AST nodes) per file | file size cap |
| resolution | O(call sites × lookup depth) | inheritance depth bounded by class count |
| impact | O(V + E) per changed entity | `max_depth`, `max_nodes` |
| SCC / cycle | O(V + E) | — |
| report | O(findings) | `max_findings` |

No stage is super-linear in a way that the budgets do not bound.
