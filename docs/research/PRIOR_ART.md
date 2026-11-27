# Prior art

Access date for all sources: **2026-11-27**. Claims marked **(verified)** were read
in the source during this research; claims marked **(prior knowledge)** are
standard facts about widely known tools that were not re-fetched in this session
and are flagged so a reader can re-check them.

The purpose of this document is to establish what already exists, so Butterfly's
claims are bounded by evidence rather than enthusiasm.

## 1. Code graph builders

### Trail of Bits Trailmark **(verified)**
- Sources: <https://github.com/trailofbits/trailmark>,
  <https://blog.trailofbits.com/2026/04/23/trailmark-turns-code-into-graphs>,
  <https://github.com/trailofbits/trailmark/blob/main/docs/graph-model.md>,
  PyPI listing (v0.5.0 notes).
- What it does: parses source with tree-sitter into a code graph (functions,
  classes, structs, traits, contracts, modules) connected by calls, inheritance,
  containment and type use; stores it in `rustworkx`; exposes a CLI and a Python
  API; framework-aware entrypoint detection (Flask, FastAPI, Spring, ASP.NET Core,
  actix-web, NestJS, Elysia, Solidity); unresolved calls stay in the graph and are
  queryable (`unresolved_calls()`); edge confidence distinguishes syntax-derived
  from heuristic.
- Built for **security review**: entrypoints, attack surface, blast radius, taint
  propagation, SARIF augmentation, graph diffs between commits.
- Overlap with Butterfly: code graph, unresolved-call transparency, graph diff,
  blast-radius queries, multi-language (Butterfly: Python only).
- Where Butterfly differs: Trailmark is a *graph and query library for security
  analysis*; Butterfly is a *change-consequence engine* with typed propagation per
  change category, cross-layer contract nodes (SQL columns, OpenAPI fields,
  configuration keys, events, declared workflows), evidence-carrying findings,
  a policy verdict layer and a test-selection plan. Trailmark has no policy
  verdict, no exit-code contract, no test selection and no counterfactual patch
  simulation.
- Lesson adopted: keep unresolved calls in the graph and make them queryable —
  Butterfly does this through the unresolved ledger and the `PARTIAL` status.

### Sourcegraph SCIP **(verified)**
- Sources: <https://scip.dev/>, <https://github.com/scip-code/scip>,
  <https://sourcegraph.com/blog/announcing-scip>.
- A language-agnostic protobuf schema for indexing source code, emitted by many
  indexers and consumed by Sourcegraph, Searchfox, rust-analyzer and Glean.
  Positions are encoded with a documented encoding (UTF-8/UTF-16/UTF-32 depending
  on the indexer).
- Overlap: an accurate symbol/reference index is exactly the input a change
  analyser wants.
- Butterfly stance: **do not compete with indexers — consume them.** SCIP import
  is on the roadmap (Phase 22) with version and repository-fingerprint validation.
  In 0.1, Butterfly resolves names itself because it must work with no external
  indexer.

### Tree-sitter **(verified via Trailmark documentation; API prior knowledge)**
- Incremental, error-tolerant parser generator with per-language grammars. It
  provides syntax trees, **not** name binding: a call expression's callee is a
  syntax node, not a resolved symbol.
- Consequence for the design: syntax extraction and semantic resolution must be
  separate stages (Butterfly: `pyextract.py` vs `resolve.py`). Language support
  cannot be claimed from a grammar alone.

### ast-grep **(prior knowledge)**
- Structural search/rewrite over tree-sitter ASTs with a pattern language; strong
  for lint rules and large-scale refactors, not for interprocedural resolution or
  change impact.
- Overlap: pattern-level structural matching; Butterfly uses the stdlib `ast` for
  extraction instead, and does not implement a pattern language.

### CodeQL **(prior knowledge)**
- Compiles code into a relational database of AST/facts and runs QL queries;
  excellent for taint and data-flow within a language; heavy build/analysis cost;
  queries are per-language and per-project.
- Overlap: fact extraction and queryable code model. Difference: CodeQL answers
  queries written by an analyst; Butterfly answers the fixed question "what could
  this change affect" with evidence and a policy verdict, in seconds, without a
  database build.

### Semgrep **(prior knowledge)**
- Lightweight pattern-based static analysis with a large rule ecosystem; no
  interprocedural call graph, no change impact.
- Overlap: rule-driven findings. Butterfly's rules are propagation rules over a
  graph, not source patterns.

## 2. Dependency/build graph tools

### Nx `affected` **(prior knowledge)**
- Computes which projects are affected by a change using the project graph and
  file-level dependency edges; designed for monorepo task orchestration.
- Overlap: "affected" computation and test/task selection.
- Difference: Nx's unit is the *project*, and its purpose is to skip work. It does
  not model SQL columns, config keys, API fields or runtime workflows, and it does
  not report uncertainty or evidence.

### Bazel query / Pants dependency inference **(prior knowledge)**
- Bazel's query language answers graph questions over build targets; Pants infers
  dependencies from imports. Both are build-system-internal and target-granular.
- Difference: Butterfly has no build system requirement, and its unit is the
  semantic entity, not the target.

### Ekstazi and regression test selection research **(prior knowledge, see ACADEMIC_RESEARCH.md)**
- Ekstazi selects tests based on changed *file* dependencies recorded from a
  previous run. High practical value; requires execution data.
- Difference: Butterfly does static selection with explicit escalation to the full
  suite when evidence is insufficient, and never executes tests.

## 3. Contract breaking-change detectors

### oasdiff **(verified)**
- Source: <https://github.com/oasdiff/oasdiff>. A Go CLI/library that compares two
  OpenAPI specs and reports breaking changes (`breaking`), a changelog, and
  checks; used in CI and GitHub Actions.
- Overlap: OpenAPI breaking-change classification.

### Buf `breaking` **(verified)**
- Source: <https://buf.build/docs/breaking/> and
  <https://buf.build/docs/breaking/rules/>. Compares a protobuf schema with a
  baseline and reports rule violations grouped in categories `FILE`, `PACKAGE`,
  `WIRE_JSON`, `WIRE`; rules are configurable with `use`/`except`/`ignore`.
- Overlap: schema compatibility rules and the "compatibility category" idea.

### Butterfly stance
- These tools are *specialists for one artifact type* and know nothing about who
  consumes the artifact in code. Butterfly's differentiator is joining the
  contract change to the consumers in the repository (OpenAPI field → endpoint →
  handler → client call), and reporting unresolved consumers as unknown.
- Where a specialist exists and is better (full OpenAPI `$ref` graphs, protobuf
  wire compatibility), the correct engineering choice is to consume its output
  rather than reimplement it — recorded as roadmap, not claimed as done.

## 4. Language servers / type checkers

### rust-analyzer, Pyright, TypeScript compiler API **(prior knowledge)**
- Provide precise name resolution and type information for one language, via a
  server protocol or a programmatic API. Pyright and tsc can produce symbol-level
  reference data; rust-analyzer emits SCIP.
- Overlap: resolution quality, far exceeding a syntax-based resolver.
- Why Butterfly does not embed them in 0.1: each is a large runtime dependency
  (Node, a Rust binary, or a Python type-checking stack), they are language- and
  version-specific, and they answer "where is this symbol" not "what could this
  change break". The roadmap path is to *import* their indexes (SCIP) and keep the
  consequence layer independent.

## 5. Local-first code knowledge graphs **(prior knowledge)**
- A broad category (ctags-based indexes, CodeQL databases locally, Trailmark,
  sourcegraph-local). Common properties: an index built once, then queried.
- Butterfly's distinction: the product is not the index but the *comparison of two
  indexes with typed propagation and evidence*. The index is a means, and is
  disposable by design (ADR 0003).

## 6. Blast-radius tools **(verified for the referenced projects' existence only)**
- `smarwat/blast-radius` (Terraform infrastructure blast radius) and
  CodeRadius's impact-evaluation documentation were consulted at the URLs given in
  the mission. They address infrastructure change impact and repository-level
  impact evaluation respectively. Neither publishes a reproducible methodology for
  code-level semantic change impact with evidence and uncertainty, so no numeric
  comparison is possible and none is claimed.
- Consequence: `docs/evaluation/COMPETITOR_BENCHMARK.md` compares *capabilities
  read from documentation*, not measured accuracy against these tools.

## 7. What this survey changed in the design

1. Unresolved references are first-class and queryable (from Trailmark).
2. Syntax extraction is strictly separated from resolution (tree-sitter's lesson).
3. Contract specialists are inputs, not competitors (SCIP, oasdiff, buf).
4. Test selection must escalate to the full suite rather than claim precision
   (Ekstazi's execution requirement vs. Butterfly's static-only stance).
5. No claim of novelty for "code graph" or "breaking change detection"; the claim
   is the composition (see `NOVELTY_AND_DIFFERENTIATION.md`).
