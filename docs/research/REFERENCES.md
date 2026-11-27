# References

All URLs accessed **2026-11-27** unless noted. "Read" means the content was
consulted during this run; "cited" means a specific claim in these documents
depends on it.

## Tools and specifications (read)

| # | Source | Used for |
|---|---|---|
| 1 | <https://github.com/trailofbits/trailmark> | Trailmark capabilities: tree-sitter parsing, rustworkx graph, unresolved calls retained, edge confidence |
| 2 | <https://blog.trailofbits.com/2026/04/23/trailmark-turns-code-into-graphs> | Trailmark purpose (security review, mutation triage) and three-phase design |
| 3 | <https://github.com/trailofbits/trailmark/blob/main/docs/graph-model.md> | `CodeGraph`/`CodeUnit`/`CodeEdge` model, confidence on edges |
| 4 | <https://github.com/trailofbits/trailmark/blob/main/docs/cli.md> | CLI shape (`--language auto`, `--allow-empty`) |
| 5 | <https://github.com/trailofbits/skills/blob/main/plugins/trailmark/README.md> | v0.5.0 SQL schema graph support, declared cross-language links |
| 6 | <https://scip.dev/> | SCIP purpose, indexers using it (Sourcegraph, Searchfox, rust-analyzer, Glean) |
| 7 | <https://github.com/scip-code/scip> | SCIP protobuf schema and bindings |
| 8 | <https://github.com/scip-code/scip/blob/main/docs/scip.md> | Index/position encoding details (UTF-8/16/32 per indexer) |
| 9 | <https://sourcegraph.com/blog/announcing-scip> | SCIP vs LSIF rationale; SemanticDB lineage |
| 10 | <https://buf.build/docs/breaking/> | `buf breaking` semantics: breaking clients/servers/generated code |
| 11 | <https://buf.build/docs/breaking/rules/> | Rule categories `FILE`, `PACKAGE`, `WIRE_JSON`, `WIRE`; `use`/`except`/`ignore` |
| 12 | <https://buf.build/docs/breaking/usage/> | Baseline configuration via `--against` |
| 13 | <https://github.com/oasdiff/oasdiff> | OpenAPI diff and breaking-change detection, CI integration |
| 14 | <https://antigravity.google/docs/skills> | Skill discovery conventions referenced by Phase 0 (see note below) |

Note on #14: the skills documentation for the target agent environment was not
retrievable in a form that could be verified during this run. Phase 0 therefore
relies on the locally installed skill directories (`.agents/skills`, `skills`) and
on the generic convention that a workspace skill directory contains
`<name>/SKILL.md`. This is recorded as a research gap in
`docs/engineering/BLOCKERS.md`, not presented as verified documentation.

## Projects referenced by capability (prior knowledge, not re-read this run)

These are standard, widely documented tools; the statements made about them in
`COMPETITIVE_ANALYSIS.md` are deliberately coarse (they do not control a
dependency, claim or metric).

- tree-sitter — <https://github.com/tree-sitter/tree-sitter>
- ast-grep — <https://github.com/ast-grep/ast-grep>
- CodeQL — <https://github.com/github/codeql>
- Semgrep — <https://github.com/semgrep/semgrep>
- Nx affected — <https://nx.dev/docs/features/ci-features/affected>
- Bazel query — <https://bazel.build/query/language>
- Pants — <https://www.pantsbuild.org/>
- rust-analyzer — <https://github.com/rust-lang/rust-analyzer>
- Pyright — <https://github.com/microsoft/pyright>
- TypeScript compiler API — <https://github.com/microsoft/TypeScript/wiki/Using-the-Compiler-API>
- Sourcegraph code intelligence — <https://sourcegraph.com/docs/code-search/code-navigation>
- `smarwat/blast-radius` — <https://github.com/smarwat/blast-radius>
- CodeRadius impact evaluation — <https://coderadius.ai/docs/impact-evaluation/>

## Academic works

Cited by name and year in `ACADEMIC_RESEARCH.md`; bibliographic details are the
standard published ones.

1. Arnold, R. S., Bohner, S. A. — *Software Change Impact Analysis* (survey
   collection), IEEE Computer Society.
2. Li, B., Sun, X., Leung, H., Zhang, S. — *A survey of code-based change impact
   analysis*, Software Testing, Verification and Reliability.
3. Weiser, M. — *Program Slicing*, ICSE 1981 / IEEE TSE 1984.
4. Ferrante, J., Ottenstein, K., Warren, J. — *The Program Dependence Graph and Its
   Use in Optimization*, TOPLAS 1987.
5. Grove, D., Chambers, C. — *A framework for call graph construction algorithms*,
   TOPLAS 2001.
6. Rothermel, G., Harrold, M. J. — *A safe, efficient regression test selection
   technique*, TOSEM 1997.
7. Gligoric, M., Eloussi, L., Marinov, D. — *Practical regression test selection
   with dynamic file dependencies* (Ekstazi), ISSTA 2015.
8. Legunsen, O., Hariri, F., Shi, A., Lu, Y., Zhang, L., Marinov, D. — *STARTS:
   A framework for statistically rigorous test selection*, 2017.
9. Falleri, J.-R., Morandat, F., Blanc, X., Martinez, M., Monperrus, M. —
   *Fine-grained and accurate source code differencing* (GumTree), ASE 2014.
10. Fluri, B., Wursch, M., Pinzger, M., Gall, H. — *Change Distilling*, TSE 2007.
11. Cousot, P., Cousot, R. — *Abstract Interpretation: A Unified Lattice Model for
    Static Analysis of Programs*, POPL 1977.
12. Reps, T., Horwitz, S., Sagiv, M. — *Precise interprocedural dataflow analysis
    via graph reachability* (IFDS), POPL 1995.
13. Tarjan, R. — *Depth-first search and linear graph algorithms*, SIAM J. Comput.
    1972.

Where a technique was not implemented, the document says why rather than implying
otherwise.
