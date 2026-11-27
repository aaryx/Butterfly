---
name: butterfly-graph-invariants
description: Guard the Butterfly consequence graph's structural invariants when changing model.py, resolve.py, graph.py or impact.py — edge direction, containment non-propagation, snapshot isolation, deduplication, bounded traversal and determinism.
---

# Butterfly graph invariants

## Purpose

Prevent the class of defect that makes a change-impact tool lie: reversed
edges, containment inflation, snapshot mixing, duplicate edges, unbounded
traversal and non-deterministic ordering. Each invariant below has a test; this
skill tells you which ones your change can break and how to verify it.

## Activation conditions

Load this skill when you modify:

- `butterfly/model.py` (Node, Edge, EdgeKind, Graph),
- `butterfly/resolve.py` (edge creation),
- `butterfly/graph.py` (traversal, SCC, paths),
- `butterfly/impact.py` (propagation rules),
- anything that serialises or loads a graph.

## Required inputs

- The failing behaviour or the intended change.
- The edge kinds involved and their documented direction
  (`docs/GRAPH_MODEL.md` §2).

## Invariants (do not regress)

1. **Direction.** Dependency edges point dependent → dependency; impact walks
   `in_edges`. Containment points container → member.
2. **Containment never propagates.** `defines`/`contains` are excluded from every
   propagation rule. A body edit must not mark the module/package/repository.
3. **Referential integrity.** An edge whose endpoint is not a node is refused and
   recorded as `W_DANGLING_EDGE`.
4. **Deduplication.** Edge identity is `(src, kind, dst)`. A second report becomes
   `meta.corroborated_by`, never a duplicate edge.
5. **Snapshot isolation.** One graph per snapshot; a finding records the snapshot of
   each hop. Removed symbols are looked up in the *old* graph.
6. **Budgets.** Every traversal takes `max_depth` and `max_nodes`; hitting one sets
   `truncated` plus a reason; truncation reaches the report and forces `PARTIAL`.
7. **Cycles terminate.** BFS keeps a `seen` set; SCC is iterative Tarjan; no
   all-paths enumeration anywhere.
8. **Determinism.** Sorted expansion, sorted buckets at `finalize()`, sorted JSON
   keys; no clock/PID/RNG in ids.
9. **Path evidence.** A finding's path is the BFS parent chain reversed, so every
   hop is a real edge.

## Applicable algorithms

Reverse BFS (impact), forward BFS (containment-independent queries), Tarjan SCC
(cycles), parent-pointer path reconstruction (evidence), DOT export with a node cap.

## Common failure modes

- Using `edge.src` where `edge.dst` is required when reconstructing a reverse path
  (this exact bug made every evidence path empty — DEF-0001).
- Adding a new edge kind and forgetting it in `DEPENDENCY_EDGES`/propagation rules.
- Traversing `defines` "just this once" for a quick feature.
- Building the new graph first and using it to find dependents of a removal.
- Serialising a set into JSON (ordering becomes hash-dependent).
- Raising a budget because a test was slow, instead of reporting truncation.

## Security considerations

Hostile graphs (cycles, fan-out, deep chains) must not exhaust memory or time.
Caps are the mitigation; never remove one to make a case pass.

## Testing expectations

- `python -m unittest tests.test_graph_algorithms` — oracle, SCC, cycles, budgets.
- `python -m unittest tests.test_impact` — propagation rules, evidence paths.
- Add a negative assertion for any new rule: what must *not* be reported.

## Acceptance criteria

1. Full suite passes (`python -m unittest discover -s tests -t .`).
2. Oracle agreement for any changed traversal.
3. New behaviour documented in `docs/GRAPH_MODEL.md`.
4. If an invariant must change, an ADR exists and the tests change with it.

## References

- `docs/GRAPH_MODEL.md`, `docs/DOMAIN_MODEL.md`, ADR 0004
- `docs/engineering/DEFECT_REGISTER.md` (DEF-0001, DEF-0005)
