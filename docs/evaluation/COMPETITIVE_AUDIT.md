# Competitive & Capability Audit (Mission 5 Phase 16)

Evidence-backed positioning comparing Butterfly against related categories of developer tools, strictly reflecting measured local capabilities without overclaiming.

| Dimension | Butterfly (`0.5.0b1`) | Generic Static SAST / Linters (`semgrep`, `ruff`, `eslint`) | Monorepo Task Runners (`nx`, `turborepo`) | Full Semantic Indexers / Compiler Services (`scip`, `CodeQL`, `tsserver`) |
|---|---|---|---|---|
| **Primary Question Answered** | *"If I change symbol/API/event/schema X, what breaks locally & across repos, and which tests & approvals are required?"* | Syntax, style, bug patterns per file | File-to-package affected target DAGs | IDE jump-to-definition or deep interprocedural security dataflow |
| **Zero-Execution Static Guarantee** | **Yes** (Python AST + isolated non-executing TypeScript Compiler API + SQL/OpenAPI parsers) | Yes | Build scripts often execute plugins/tasks | `CodeQL` builds often compile target repo |
| **Runtime Dependencies (Core Engine)** | **0** (Python stdlib core; optional Node `typescript` isolated for TS/JS) | Standalone binaries / Node toolchains | Node / Rust daemon + workspace config | JVM / C++ / Node language server |
| **Honesty & Uncertainty Contract** | Explicit `COMPLETE` vs `PARTIAL`, `unkFP = 0/89` on fresh unseen sites, `--strict` exits `4` | Rule-based findings without snapshot-completeness gates | Assumes lockfile/project graph completeness | Soundness varies by query |
| **Cross-Repo Contracts (HTTP / Events / SDKs)** | Native federated workspace (`EXPOSES_API`, `CONSUMES_API`, `PUBLISHES`, `SUBSCRIBES`, `DEPENDS_ON`) | Single-repo rules unless custom | Package-level only (`package.json`) | Cross-repo via uploaded LSIF/SCIP registries |
| **Runtime Evidence Fusion** | OTel / LCOV / Istanbul / coverage-json ingestion with SHA & hash staleness quarantine | Rare | Test/build remote cache logs only | Separate observability platforms |
| **Counterfactual Patch Simulation** | Native `simulate --patch` & A/B `compare` with unresolved-growth warning | N/A | N/A | N/A |
| **Measured Trade-offs / Weaknesses** | Python `call_resolution_rate` conservative on dynamic wrappers (`anyio` 0.89 F1); requires isolated Node+`typescript` for TS/JS; single-host 1M sparse-chain ~764 MB (dense 1M beyond comfortable 7 GB laptop RAM) | Far larger rule catalog (`semgrep`/`CodeQL`) for taint & CVE signatures | Native incremental task execution & remote caching | Full IDE refactoring & deeper generic dataflow (`CodeQL`) |
