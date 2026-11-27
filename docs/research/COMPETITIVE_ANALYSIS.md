# Competitive analysis

Access date: 2026-11-27. Every cell in the matrix is either (a) verified from the
project's documentation during this research, (b) marked `?` because it was not
verified, or (c) marked `—` because the documented scope excludes it.

Butterfly's column describes **this repository's verified behaviour**, not its
ambitions.

## Capability matrix

| Capability | Butterfly 0.1 | Trailmark | SCIP | CodeQL | Semgrep | Nx affected | oasdiff | Buf breaking | Ekstazi |
|---|---|---|---|---|---|---|---|---|---|
| Multi-language parsing | Python only | yes (tree-sitter) | n/a (format) | several | many | JS/TS ecosystem | n/a | protobuf | JVM |
| Symbol-level call graph | yes (documented resolution) | yes | provides symbols/refs | yes | — | project graph | — | — | — |
| Unresolved references retained | yes (ledger + status) | yes | ? | partial | n/a | — | — | — | — |
| Semantic (not textual) diff | yes | graph diff | — | — | — | file-level affected | spec diff | schema diff | file deps |
| Typed propagation per change category | yes | query-driven | — | query-driven | — | — | rules per change type | rules per category | — |
| SQL schema ↔ code | yes (subset) | SQL schema graphs (v0.5) | — | via queries | — | — | — | — | — |
| OpenAPI ↔ code consumers | yes (literal URLs) | — | — | — | — | — | spec only | — | — |
| Configuration keys | yes | — | — | — | — | — | — | — | — |
| Events/topics | yes (literal) | — | — | — | — | — | — | — | — |
| Business workflow declarations | yes | — | — | — | — | — | — | — | — |
| Evidence paths + grades | yes | edges carry confidence | — | query results | findings | — | change list | rule id | — |
| First-class uncertainty status | yes (`PARTIAL`, blocking codes) | partial (unresolved query) | — | — | — | — | — | — | — |
| Policy verdict separate from findings | yes (4 verdicts, exit codes) | — | — | query alerts | rule severity | — | exit status | exit status | — |
| Test selection plan | yes (static, escalates) | — | — | — | — | yes (task-based) | — | — | yes (dynamic) |
| Counterfactual patch simulation | yes | — | — | — | — | — | — | — | — |
| Executes analysed code | **no** | no | n/a | build only | no | no | no | no | **yes** (test runs) |
| Runtime/coverage evidence | no (roadmap) | — | — | — | — | — | — | — | yes |
| Local-first, no network | yes | yes | yes | yes | yes (rules fetch optional) | yes | yes | yes | yes |
| Runtime dependencies | none | tree-sitter, rustworkx | protobuf | engine + DB build | binary | Node | Go binary | Go binary | JVM |

## Where Butterfly is weaker (stated deliberately)

1. **One language.** Trailmark, CodeQL and Semgrep cover many; Butterfly covers
   Python and *says so* in every report.
2. **No type precision.** Pyright/rust-analyzer-class resolution is materially
   better. Butterfly's call resolution rate on the acceptance fixture is 61.9%
   overall, 74.3% excluding local receivers, and it publishes both numbers.
3. **Contract depth.** oasdiff and Buf implement complete, rule-configurable
   compatibility suites for their formats; Butterfly implements a documented
   subset and does not resolve `$ref` or protobuf wire compatibility.
4. **No empirical corpus yet.** CodeQL/Semgrep/Ekstazi have published evaluations
   and years of field use. Butterfly's evaluation is a labelled fixture suite
   (`docs/evaluation/`), which supports claims about fixtures only.
5. **No ecosystem.** No rule marketplace, no editor integration, no hosted PR bot.

## Where Butterfly is meaningfully different

1. **The unit of output is a consequence with evidence**, not a graph query result
   or a lint finding: change → path → affected entity → rule → limitation.
2. **Cross-layer propagation in one graph.** A column removal reaches the SQL
   statement, the service function, the endpoint handler, the client that calls it
   and the declared workflow — in one traversal, with the layer boundary as a node.
3. **Uncertainty is a product surface with policy consequences**: `PARTIAL` status,
   blocking limitation codes, `UNKNOWN` verdict, exit 4.
4. **Policy is separate from analysis**, so the same analysis can serve an
   advisory pipeline and a merge gate without re-running.
5. **Counterfactual analysis of a patch without touching the tree**, including
   comparing two candidate patches.

## Honest competitive positioning

Butterfly is not a replacement for a type checker, an indexer, a contract linter or
a test runner. It is the layer that consumes their outputs (roadmap) and answers
the reviewer's question end-to-end for one language today. The defensible claim is
*composition plus honesty*, not superiority on any single axis.
