# Changelog

All notable changes to this project. Format loosely follows Keep a Changelog;
versions follow Semantic Versioning once 1.0 is reached. Every entry describes
behaviour that exists in the tagged tree.

## [0.5.0-phoenix] — 2026-11-28

Mission 5 (Project Phoenix) engineering hardening, TS/JS recall remediation,
independent unseen holdout evaluation, sustained fuzzing/mutation, security
red-teaming, and release-readiness audit (`ADAPTER_VERSION = "0.5.1"`, zero runtime
Python dependencies; Windows 11 verified; hosted GitHub Linux/macOS CI awaits
push approval).

### Added & Changed
- **TypeScript/JavaScript Recall Remediation (`987bd87`)**:
  - `butterfly/_ts_extractor.cjs`, `butterfly/tsadapter.py`, `butterfly/resolve.py` (`ADAPTER_VERSION = "0.5.1"`): nested `FunctionDeclaration` binding capture, inline arrow/function-expr parameter locals, `PropertyAccessChain`/`CallChain`/`NonNullExpression` chains, guarded `resolveCallViaChecker` rejecting signatures/`.d.ts`/any/unknown/ambiguous unions/outside-repo paths, batch budget `120` + split-retry on code `2`.
  - External TS/JS corpus (`eval_ts_external.py`, 367 sites): held-out F1 jumped **`0.8664 -> 0.9600`**, overall **`0.9632`**, **`unkFP = 0/67`**, commit `semAcc = 0.9804` (`held_out = 1.0000`).
- **Fresh Independent Unseen Holdout Evaluation (`benchmarks/eval_fresh.py`, `docs/evaluation/FRESH_EVALUATION.md`)**:
  - 7 unseen repositories (`jinja`, `anyio`, `ky`, `ufo`, `immer`, `ofetch`, `marked`) with frozen SHA-256 manifests (`555` call sites, `116` commits): overall call-site `P=0.9661, R=0.9415, F1=0.9536`, **`0/89` unknown FPs**, commits `semAcc=0.8534`, `evPath=1.0000`, `0` parse errors.
- **Hardening, Security, Scale & Coverage**:
  - Hardened `evidence.py` (strict `_as_int`, URL/bearer query secret redaction via consolidated `util.redact_secrets`), `fusion.py` (deterministic sorting/dedup, conflict guard), `architecture.py` (normalized cross-platform `path_prefix`), `workspace.py` (`realpath` containment, bridge dedup, `ambiguous_package_owner` blocking), and `cli.py` (`--strict-warn` on `policy check`, resolved violations in `architecture explain`).
  - Expanded test suite to **`275` tests (`OK`, `skipped=1`)** covering 12 developer journeys (`test_developer_journeys.py`), shallow/CI PR gates (`test_ci_simulations.py`), memory retention (`test_performance_retention.py`), red-team bypasses (`test_security.py`), and edge branch completion (`test_branch_completion.py`).
  - Coverage: **separate `93.14%` statement (`8,420/9,040`) and `85.17%` branch (`3,308/3,884`)**.
  - Mutation suite expanded to **`106/106` (100.0%) KILLED** (`benchmarks/mutate.py`); sustained fuzzing **`78,750` executions in `120.011s`** (`0` failures, `3.82 MB` peak, `benchmarks/fuzz.py`); test-selection evaluation (`benchmarks/eval_test_selection.py`, `all_safe=true`, `1.00` recall); flagship distributed demo (`scripts/flagship_demo.py`); competitive audit (`docs/evaluation/COMPETITIVE_AUDIT.md`); SBOM updated (`docs/sbom.cdx.json` `v4`); GitHub community templates & `CODE_OF_CONDUCT.md`.

## [0.4.0-distributed-beta] — 2026-11-27

Mission 4 distributed intelligence, runtime evidence fusion, architectural
governance, and release hardening (Python 3.11+ stdlib core runtime, zero
third-party Python runtime deps, Windows 11 verified; Linux/macOS CI remains `NOT_EXECUTED`).

### Added & Changed
- **Runtime Evidence & Multi-Source Fusion (`butterfly/evidence.py`, `butterfly/fusion.py`)**:
  - `butterfly evidence import|validate|list|inspect|status|clear` supporting `native`, `otel`, `coverage-json` (with per-test contexts), `lcov`, `istanbul`, and `service-deps` under strict 16 MiB / 50k records / 32-depth bounds, path containment, secret attribute redaction, and `MATCHED`/`PARTIALLY_MAPPED`/`STALE`/`UNVERIFIED`/`REJECTED` snapshot classification.
  - Non-inflated fusion provenance (`static_resolved`, `contract_derived`, `declared`, `runtime_observed`, `test_coverage_observed`, `historical_correlation`), `STALE` quarantine, runtime-only gap detection, and explicit conflict records.
- **Multi-Repository Workspace Federation (`butterfly/workspace.py`)**:
  - `.butterfly-workspace.json` federation + `butterfly workspace init|validate|status|index|analyze|graph`, namespace isolation (`<repo_id>::<qualname>`), cross-repo HTTP/OpenAPI, EventBus, and package manifest bridges, and missing-required-repo `PARTIAL` completeness gate.
- **Architectural Governance & Evolution (`butterfly/architecture.py`, `butterfly/evolution.py`)**:
  - `.butterfly/architecture.json` rules (`forbid_dependency`, `layer_order`, `service_isolation`, `no_cycles`, `public_api_only`, `critical_module_guard`) with baseline diffing (`new`/`existing`/`resolved`) and `butterfly architecture check|diff|explain|cycles|report`.
  - Bounded `FactCache`-backed commit history & symbol timeline (`butterfly history`, `butterfly evolution`) with explicit `historical_correlation` labeling.
- **Packaging & TS Hardening**:
  - Isolated wheel/backend TS resolution + `butterfly backend doctor|status`, TS `FactCache` keyed with `(content_hash, tsconfig + file-tree digest)` (`DEF-0036`), `Object.create(null)` prototype-key safety (`DEF-0035`), SHA-pinned GitHub Actions (`DEF-0018`), container severity downgrade (`DEF-0007`, ADR 0006), compact tuple `_out`/`_in` graph storage (`model.py`), and external TS/JS evaluation (`docs/evaluation/EXTERNAL_TS_EVALUATION.md`, 367 call sites + 51 commits).

## [0.2.0-beta-candidate] — 2026-11-27

Beta candidate hardening (Python 3.11+ stdlib only, Windows verified; Linux/macOS CI,
external public repo clones, and offline `setuptools` packaging remain open).

### Added & Changed
- Adapter v0.2.0: nested scopes/closures, explicit re-export resolution, local/class/alias
  propagation, constructor/`super()`/`self.attr` resolution, parameter annotation `INFERRED`
  edges (`potential_consequence`), multi-method router prefixes, `star_import` &
  `ambiguous_receiver` blocking categories.
- Impact-scoped uncertainty (`--scope repository|change` on `analyze`, `check`, `policy check`)
  fixing `DEF-0008` while preserving global `PARTIAL` visibility and non-safety disclaimers.
- Human report `Blocking limitations N (codes...)` summary (`DEF-0021`).
- Performance: `O(1)` candidate lookup (`_by_short_name`), batched SQLite commits, and full
  deserialization of Phase 2 `FileFacts` in `store.py`.
- Reproducible stdlib evaluation (`benchmarks/eval_corpus.py`), mutation (`benchmarks/mutate.py`),
  fuzzing (`benchmarks/fuzz.py`), 1M-node scaling (`benchmarks/scale_1m.py`), and CycloneDX 1.5
  SBOM (`docs/sbom.cdx.json`).

### Fixed
- OpenAPI operations resolved before `_resolve_calls()`, `from . import submodule` treated
  as relative import, dynamic framework calls never counted as resolved, anchored `.gitignore`
  matching, ambient `GIT_DIR` scrubbing, and ANSI/bidi/newline sanitization in Markdown/human output.

## [0.1.0] — 2026-11-27

First verified alpha. Python 3.11+ (verified on 3.14), Git required, zero runtime
dependencies.

### Added

**Analysis**
- Repository discovery with ignore rules, language detection, file classification
  (`analyzed`, `ignored`, `unsupported`, `missing`, `unreadable`), content hashing,
  size/count caps and symlink containment.
- Snapshots from the filesystem, the Git index, committed trees (via
  `git cat-file --batch`) and in-memory overlays.
- Python extraction via the standard library `ast`: modules, functions, methods,
  classes, constants, imports, calls, attribute reads, SQL literals, environment
  reads, decorators, parameters and annotations.
- Resolution for modules, imports (absolute/relative/aliased), class-qualified
  calls, `self`/`cls` receivers, single and multiple inheritance, and module
  attribute chains — with an unresolved ledger (category, reason, candidates,
  blocking flag, effect).
- Unified consequence graph: 16 node kinds, 15 edge kinds, forward/reverse indexes,
  edge deduplication with corroboration metadata, referential integrity and
  snapshot isolation.
- Graph algorithms: reverse/forward BFS with budgets, iterative Tarjan SCC, cycle
  detection, shortest-path evidence reconstruction, DOT export, and an independent
  `reachable()` oracle used by tests.
- Semantic Git diff with typed change categories, non-semantic classification
  (comments, formatting, docstrings, alias-only imports) and rename heuristics that
  stay uncertain.
- Typed consequence propagation with per-category edge rules, severity rubric,
  deduplication, deterministic numbering and evidence paths.
- Cross-layer analysis: OpenAPI operations and response fields, SQL tables/columns
  and migrations, configuration keys and declarations, events, and declared
  business workflows.

**Product surfaces**
- CLI: `init`, `doctor`, `index`, `status`, `analyze`, `diff`, `impact`, `explain`,
  `graph`, `coverage`, `tests`, `simulate`, `compare`, `policy`, `check`, `report`,
  `cache`, `version`.
- Exit-code contract 0/1/2/3/4 with `--strict` and `--require-complete`.
- Policy engine with six rule types and separate `PASS`/`WARN`/`FAIL`/`UNKNOWN`
  verdicts.
- Test selection plan with escalation triggers; never claims unselected tests are
  safe.
- Counterfactual simulation of a patch or a symbol removal, and comparison of two
  patches, without touching the working tree.
- Human, JSON, Markdown and SARIF reports; no ANSI escapes in machine output;
  `NO_COLOR` respected.
- SQLite fact cache (content-hash keyed), disposable index and last-analysis
  artefacts; `cache status`/`cache clear` scoped to Butterfly-owned data.

**Verification**
- 165 `unittest` tests: unit, integration, end-to-end CLI, property-based
  (determinism, oracle agreement, incremental equivalence), security and
  adversarial input.
- Seven acceptance scenarios on `fixtures/butterfly-commerce-lab`.
- Benchmarks: synthetic graphs at 1 k/10 k/100 k nodes in five shapes, plus the
  full pipeline; measured numbers in `docs/PERFORMANCE.md`.
- Statement coverage harness (`benchmarks/coverage.py`): 81.4% overall.

**Documentation**
- Vision, product specification, architecture, domain and graph models, CLI
  specification, analysis contract, language support, threat model, policy rules,
  performance, roadmap, five ADRs, research (prior art, competitive analysis,
  academic grounding, algorithm evaluation, technology selection, novelty),
  evaluation (methodology, datasets, accuracy, false-positive/negative registers),
  and engineering logs (plan, progress, decisions, blockers, defect register,
  release gates, continuation, standards, toolchain, skill inventory and routing).

### Known limitations

- Python only; other code files force `PARTIAL`.
- No type inference: calls on parameters/locals are unresolved (`local_binding`).
- Dynamic constructs (`importlib`, `getattr`, computed SQL/URLs) are unresolved and
  blocking; with `--strict` they make every change exit 4 (DEF-0008).
- OpenAPI `$ref` and YAML are not supported; SQL support is a documented subset.
- Container entities (module, file) can appear as affected consequences
  (DEF-0007).
- No mutation or fuzz campaign, no SBOM, and Linux/macOS CI has not been executed.
- The editable install (`pip install -e .`) was not verified in the build
  environment (`setuptools` absent, B-09); run `python -m butterfly` from the
  checkout.
- No real-repository precision/recall evaluation.

### Security

- Analysis never executes repository code; Git is used read-only with hooks,
  fsmonitor and external diff disabled; analysis roots and symlinks are contained;
  report output excludes configuration values and secret literals.
- See `SECURITY.md` and `docs/THREAT_MODEL.md`, including residual risks and the
  absence of SHA-pinned CI actions (DEF-0018).
