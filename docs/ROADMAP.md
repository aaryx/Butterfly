# Roadmap

Status vocabulary: **IMPLEMENTED** (code exists and is exercised),
**VERIFIED** (tests assert the behaviour and pass), **PARTIAL** (implemented within
a documented subset), **NOT_STARTED**, **BLOCKED**.

## 0.1 — Python change intelligence (current)

| Capability | Status | Notes |
|---|---|---|
| Repository discovery, classification, hashing | VERIFIED | ignore rules, symlink policy, size/count caps |
| Python extraction (symbols, calls, imports, SQL, env, decorators) | VERIFIED | stdlib `ast` |
| Symbol resolution (modules, names, aliases, bases, chains) | VERIFIED | documented rules, unresolved ledger |
| Unified consequence graph | VERIFIED | 16 node kinds, 15 edge kinds, invariants tested |
| Semantic Git diff (merge-base, staged, working tree) | VERIFIED | snapshots isolated |
| Typed propagation + evidence paths | VERIFIED | per-category rules, bounded traversal |
| Uncertainty and coverage metrics | VERIFIED | `PARTIAL` status, blocking codes |
| HTTP/OpenAPI contract analysis | PARTIAL | JSON only, `$ref` not resolved |
| SQL schema analysis | PARTIAL | documented dialect subset |
| Configuration analysis | PARTIAL | keys only; YAML values not parsed |
| Event analysis | PARTIAL | literal topics, one framework shape |
| Workflow declarations | VERIFIED | declared evidence, unresolved members reported |
| Test selection plan | VERIFIED | never executes tests, escalates on weak evidence |
| Policy engine | VERIFIED | 6 rule types, separate verdicts |
| Counterfactual simulation (patch, symbol removal, compare) | VERIFIED | in-memory overlay, Git untouched |
| Incremental fact cache | VERIFIED | equivalence to full rebuild tested |
| JSON / Markdown / SARIF / human reports | VERIFIED | deterministic, schema-versioned |
| Benchmarks | VERIFIED | `benchmarks/bench.py`, measured results in `docs/PERFORMANCE.md` |
| Cross-platform CI | PREPARED, NOT VERIFIED | workflows written; only Windows has executed |
| Rust core | BLOCKED | no toolchain in the build environment; see ADR 0001 |

## 0.2 — Depth before breadth

1. **YAML configuration and OpenAPI** (parser without a dependency: a documented
   subset, refusing what it cannot parse).
2. **`$ref` resolution inside one OpenAPI document**, with cycle handling.
3. **Framework breadth for Python**: Django/DRF routes, Celery task publishers,
   SQLAlchemy models as schema declarations.
4. **Rename detection hardening**: require body-hash equality plus import-graph
   agreement; report ambiguous renames as uncertain.
5. **Reference tracking for closure captures** (currently flow-insensitive
   local shadowing loses some edges).
6. **Coverage/trace import** (Phase 22) as an explicitly authorised extension,
   tagged with snapshot, environment and freshness.

## 0.3 — Second language

TypeScript/JavaScript, chosen because HTTP contracts and monorepos are where
cross-layer analysis pays off. Prerequisite: every capability in
`docs/LANGUAGE_SUPPORT.md` declared for TS before any code is written, and a
fixture per declared category.

## 0.4 — Empirical validation at scale

- A held-out corpus of public Python repositories with annotated changes.
- Precision/recall per change category, with the unknown rate disclosed.
- Comparison against file-level and module-level baselines.
- A false-negative register maintained as a first-class artefact.

The 0.1 evaluation (`docs/evaluation/`) uses labelled fixtures only; it does not
support any claim about real-world precision.

## Explicitly not planned

- SaaS analysis of private code.
- Autonomous merge approval.
- An LLM-authored impact narrative presented as analysis.
- A GUI.
- A plugin marketplace.

## Rust track (decision pending)

A Rust port is architecturally straightforward (the module boundaries are already
crate-shaped) and would bring tree-sitter multi-language extraction and petgraph
performance. It is blocked on a build environment with a Rust toolchain; see
`docs/adr/0001-python-reference-implementation.md` for the conformance-oracle
strategy that makes a port verifiable rather than a rewrite gamble.
