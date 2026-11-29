# Progress log

Newest last. Every entry records the command that established the result.

## Checkpoint 0 — environment

- Audited OS (Windows 11), shell (Git Bash), Python 3.14.3, Git 2.56, Node 24,
  Bun 1.4.2. No Rust toolchain (`cargo --version` → not found), no pytest, no
  coverage/mutation/fuzz tooling.
- Workspace contained 140 skills duplicated into `skills/` and `.agents/skills/`,
  a `skills-lock.json` (v2, 140 pinned entries), and nothing else.
- **Not a Git repository**; no `git init` was performed (that is the user's
  decision) and nothing was committed or pushed.

## Checkpoint 1 — Milestone A vertical slice

Implemented `butterfly/` (discovery, source snapshots, `ast` extraction, resolver,
graph, semantic diff, impact, uncertainty, policy, store, engine, report, CLI) and
`fixtures/butterfly-commerce-lab` (21 analysed files).

- `python -m unittest discover -s tests -t .` → `Ran 104 tests ... OK` at this
  checkpoint.
- Baseline on the fixture: 96 nodes / 154 edges; 42 call sites → 26 edges
  (61.9%); status `PARTIAL` (dynamic SQL + dynamic API consumer).

## Checkpoint 2 — defects found by end-to-end runs

Each of these was caught by running the tool, not by reading it. All fixed with a
regression test (details in `DEFECT_REGISTER.md`):

1. reverse path reconstruction used `edge.src` → every finding had an empty path;
2. `self`/`cls` treated as locals → no method edges;
3. first-party missing imports became "external";
4. path-prefix exclusions excluded sibling directories;
5. endpoint identity included the source path → duplicate endpoint entities;
6. `INSERT` column order not preserved;
7. declared columns had no location → evidence could not cite the schema;
8. config keys keyed per file → a rename looked like an unrelated addition;
9. `cache clear` guard was bypassable;
10. `.env` classified unsupported (dotfile, no extension).

## Checkpoint 3 — Phase 17 test expansion

Added `tests/test_cli.py`, `tests/test_simulate.py`, `tests/test_security.py`,
`tests/test_properties.py`.

- First run: 5 failures + 1 error, all real:
  - `doctor` raised `AttributeError: 'Namespace' object has no attribute 'format'`
    (missing `--format` registration) → fixed, exit 3 was correct for an internal
    error but the command was broken;
  - `cache status` created the cache file it reported on → status is now read-only;
  - analysis left `?? .butterfly/cache.sqlite3` in `git status` → the store now
    writes `.butterfly/.gitignore` (`*`);
  - `"/etc"` and `C:foo` roots passed the Windows escape check → drive-relative and
    POSIX-absolute forms are rejected;
  - `.env` was not analysed at all → dotfile language detection;
  - a randomised edit sequence committed an empty commit → test now skips no-op
    commits.
- After repairs: `Ran 165 tests ... OK (skipped=1)`.
- One test was corrected after inspection rather than the code: the secret-hygiene
  test asserted a key that already existed in the base graph, so it exercised no
  change; it now uses a key unique to the `.env` fixture. This is a test fix with a
  stated reason, not a weakened assertion.

## Checkpoint 4 — performance and coverage

- `python benchmarks/bench.py --sizes 1000 10000 100000` → table in
  `docs/PERFORMANCE.md`. Fixture pipeline: cold 0.560 s, warm 0.344 s, no-cache
  0.410 s, 7 findings.
- `python benchmarks/coverage.py` → 165 tests, **81.4%** statement coverage
  (5 231 / 6 424), after adding an in-process CLI replay so `cli.py` is measured
  (subprocess runs are invisible to `trace`).
- `util.py` measures 0% (DEF-0017): a harness artefact, reported rather than
  adjusted.

## Checkpoint 5 — documentation and release preparation

- Wrote the specification, research, evaluation and engineering documents listed in
  `README.md`; every numeric claim carries its command and machine.
- Wrote `AGENTS.md`, `README.md`, `LICENSE` (Apache-2.0), `NOTICE`, `SECURITY.md`,
  `CONTRIBUTING.md`, `CHANGELOG.md`, `.gitignore`, CI workflows and three
  project-specific skills (43 Markdown documents in `docs/`).
- Ran the README quick start verbatim. It exposed two real problems, both fixed:
  (a) the fixture is not a Git repository, so `--base HEAD~1` could not work in
  place — the README now inspects it read-only and builds a two-commit copy;
  (b) `python -m butterfly` does not resolve outside the checkout, and
  `pip install -e .` fails because `setuptools` is absent (B-09) — the README now
  documents the verified method and marks the install path as unverified.
- Final verification: `python -m compileall -q butterfly` → exit 0;
  `python -m unittest discover -s tests -t .` → `Ran 165 tests ... OK (skipped=1)`;
  `analyze` on the two-commit copy → 2 callers, endpoint, 2 workflows, 3 tests;
  `check --strict` → exit 4; `check` → exit 0; `explain IMPACT-0001` → real edge and
  location. Generated cache/index artefacts removed from the fixture afterwards and
  the suite re-run green.

## P0-05 — skill use demonstration (non-destructive)

Per the Phase 0 acceptance criterion ("the agent can demonstrate actual skill use
through a small non-destructive task"):

- `systematic-debugging` was applied to the failing `doctor` command: reproduce
  (run it), isolate (the traceback named `args.format`), hypothesise (the parser
  never added `--format` for `doctor`), fix, re-run, verify by full suite.
- `property-based-testing` was applied to the incremental-equivalence invariant:
  randomised edit sequences with fixed seeds, comparing canonical documents.
- `open-sourcing` and `unslop-writing` guided README structure; the skill's
  anti-marketing rule is why the README has a "limitations" section above the
  roadmap.

No skill script was executed.

## Checkpoint 6 — Mission 2 (Phases 0–17: Semantic, Empirical, Safety & Scale Hardening)

- **Baseline & Governance (Phases 0–1):** Independently verified baseline (165 tests, 23 `butterfly/` modules / 8,298 lines, 81.4% coverage), updated `.gitignore` & `pyproject.toml`, verified outside-repo & spaces+Unicode CLI execution; initialized local Git `main`. Offline `pip install -e .` remains **BLOCKED (B-09)** due to absent `setuptools`.
- **Semantic Resolution v0.2 & Scoped Uncertainty (Phases 2–3):** Bumped `ADAPTER_VERSION = "0.2.0"`, fixed nested scopes, closures, re-exports, aliases, constructor/`super()`/`self.attr` tracking, type-annotated receiver inference (`INFERRED`/`POTENTIAL`), multi-method router prefixes, `star_import`/`ambiguous_receiver` honest unknowns, `DEF-0021` (`Blocking limitations N`), and `DEF-0008` (`--scope change` keeping global `PARTIAL` visible while evaluating change-scoped completeness).
- **Empirical Evaluation Laboratory (Phase 4):** Fixed `_apply_openapi()` build ordering (`DEF-0023`) and `from . import submodule` resolution (`DEF-0024`). Built `benchmarks/eval_corpus.py`, `docs/evaluation/corpus_manifest.json` (external public GitHub clones marked `BLOCKED`, B-07), and 247 independently AST-verified call-site labels (`docs/evaluation/call_site_labels.json`).
  - `python benchmarks/eval_corpus.py`: 247 call sites **P=0.9931 / R=0.9796 / F1=0.9863** (`butterfly-held`: P=0.9836, R=1.0000); 32 scenarios **P=1.0000 / R=0.9000 / F1=0.9474** (4/4 formatting zero-FP, 4/4 scope accuracy) vs 4 baselines (`direct_only` F1=0.8679, `naive_transitive` F1=0.7241, `file_level` F1=0.6774, `module_import` F1=0.5490).
- **Verification, Profiling & Hardening (Phases 5–13):**
  - Added BFS shortest-distance / Tarjan SCC oracles and adversarial `semdiff` tests (`test_graph_algorithms.py`, `test_semdiff.py`, `test_properties.py`).
  - Profiled (`cProfile`/`tracemalloc`), fixed `FactCache` `facts_from_dict` loss of Phase 2 fields (`DEF-0025`), batched SQLite commits, and indexed `_by_short_name` (`DEF-0028`, cutting 68-file self-host build from 12.510s profiled to 4.375s / 17.9 MB).
  - Mutation campaign (`python benchmarks/mutate.py`): **19/20 (95.0%) KILLED** across isolated sandbox copies; killed 3 uncovered mutants (`M04`, `M08`, `M15`), 1 defensive-invariant survivor (`M03`).
  - Fuzz campaign (`python benchmarks/fuzz.py --iterations 1000`): **4,000 executions in 0.989 s, 0 failures**; suppressed `SyntaxWarning` on hostile Python syntax and fixed terminal C1/bidi/newline & `report.py` sanitization (`DEF-0026`).
  - Coverage & Security (`tests/test_discovery_git_engine.py`, `tests/test_security.py`): fixed anchored `.gitignore` (`DEF-0027`), scrubbed ambient `GIT_DIR`/`GIT_EXTERNAL_DIFF`, generated CycloneDX 1.5 JSON SBOM (`docs/sbom.cdx.json`).
  - 1M-node scaling (`python benchmarks/scale_1m.py`): linear scaling up to **1,000,000 nodes / 999,999 edges** (`26.935 s` build, `1,384.8 MB` peak traced memory, `1.31 ms` reverse BFS, `5.864 s` SCC).
  - Final suite verification: `python -m compileall -q butterfly` (exit 0), `python -m unittest discover -s tests -t .` (**Ran 208 tests in 76.916s, OK (skipped=1)**), `python benchmarks/coverage.py` (**84.3%, 6412/7604**; `engine` 91.1%, `policy` 93.3%, `impact` 93.1%, `semdiff` 92.0%, `report` 95.3%, `model` 90.3%, `testimpact` 91.9%), 15/15 E2E developer CLI journeys passed.

## Checkpoint 7 — Mission 3 (Cross-Language, Behavioral & External Validation)

- **Packaging & External Evaluation (Phases 0–3, `aa3e0cf`–`66e1ae6`):**
  - Closed `B-09` cleanly via `.venv` (`twine check dist/*`, clean-venv wheel install/uninstall/CLI smoke tests, `tests/test_packaging.py`) with zero third-party Python runtime dependencies in `pyproject.toml`.
  - Fixed `FN-11` (`IfExp`), `FN-12` (`Runner().execute()`), `FN-13` (`EventBus` + `R13-EVENT-FLOW`), `M03`, and real mutual alias `RecursionError` (`DEF-0029` found on `psf/requests`).
  - Closed `B-07` locally via read-only shallow clones under `.eval-corpus/` (`requests`, `click`, `httpx`, `flask`, `fastapi`): `.\.venv\Scripts\python.exe benchmarks/eval_external.py` -> **320 source-verified call sites** (`overall P=0.9701, R=0.9848, F1=0.9774`; `held_out P=1.0000, R=0.9875, F1=0.9937`, `0/34` over-claim FP on unknowns) and **52 real historical Git commits** (`overall semAcc=0.9808, noop=5/6, symR=0.9902, guardFP=0, evPath=1.0000, fallback=1.0000`; `held_out semAcc=1.0000, noop=4/4, symR=0.9934`). Preserved original `benchmarks/eval_corpus.py` (`32` scenarios `P=1.0000, R=0.9667, F1=0.9831`).
- **Adapters, TypeScript Backend & Cross-Language Bridging (Phases 4–6, `4e2b272`–`2878242`):**
  - Added versioned IR + `AdapterRegistry` (`butterfly/adapters.py`, `ADAPTER_VERSION = "0.5.0"`), wired into `doctor` and `coverage`.
  - Installed isolated `typescript@5.9.3` (Apache-2.0) under `.butterfly-backends/ts/` with synthetic non-executing `ts.CompilerHost` (`_ts_extractor.cjs`, `butterfly/tsadapter.py`, `tests/test_typescript.py`).
  - Added service-scoped HTTP/Event/OpenAPI/SQL identity (`butterfly/services.py`), `R14-API-EXPOSURE-FLOW`, and cross-language propagation (`tests/test_cross_language.py`).
- **Behavioral Intelligence, Contracts, Compare, Slice, Scale & Audit (Phases 7–13, 17–23, `37ded9b`–final):**
  - Added `butterfly/behavior.py` + `failure_mode` propagation (`DEF-0033` fixed via fuzzing), expanded OpenAPI/SQL contract diff & migration sequence tracker (`DEF-0030`, `DEF-0031`), enhanced `compare` (`smaller_not_safer_warning`, `uncertainty_delta`, `workflow_delta`), added `butterfly slice` with `redact_secrets()` (`tests/test_compare_slice.py`).
  - Added `__slots__` + lazy `_meta` + string interning in `butterfly/model.py`: `.\.venv\Scripts\python.exe benchmarks/scale_1m.py` cut 1M-node chain peak memory by **32.9%** (`1,384.8 MB` -> **`929.2 MB`**, `24.705s` build, `0.00120s` reverse BFS) and measured 6 additional 50k shapes.
  - Built 3-service polyglot flagship lab `fixtures/butterfly-polyglot-commerce-lab` + `tests/test_polyglot_lab.py` (fixed `DEF-0031`, `DEF-0032`).
  - Final verification after all code edits: `.\.venv\Scripts\python.exe -m compileall -q butterfly` (exit 0), `.\.venv\Scripts\python.exe -m unittest discover -s tests -t .` (**Ran 237 tests in 127.397s, OK (skipped=1)**), `.\.venv\Scripts\python.exe benchmarks/coverage.py` (**84.8%, 8,690/10,250**), `.\.venv\Scripts\python.exe benchmarks/mutate.py` (**32/32 = 100.0% KILLED**), `.\.venv\Scripts\python.exe benchmarks/fuzz.py --iterations 1000` (**4,500 executions in 1.142s, 0 failures**). `B-06` (Linux/macOS CI runners) remains `NOT_EXECUTED`.

- **Mission 4A (Baseline Hardening, Packaging TS Backend, Branch Coverage & External TS/JS Evaluation)**:
  - Closed/dispositioned `DEF-0007` (`docs/adr/0006-container-consequences-and-coverage.md`, container severity downgrade + sort rank in `butterfly/impact.py`), `DEF-0017` (`benchmarks/coverage.py` reload + dev-only `coverage 7.17.5` branch measurement in `pyproject.toml`), and `DEF-0018` (40-char commit SHA pins across `.github/workflows/ci.yml` & `butterfly-pr.yml`).
  - Fixed `config.py` empty-roots check, `adapters.py` circular import via `_LazyAdapterRegistry`, `tsadapter.py` / `_ts_extractor.cjs` installed-wheel TypeScript discovery (`DEF-0034`), bounded batch chunking, `Object.create(null)` prototype-key safety (`DEF-0035`), and TS `FactCache` integration keyed with `(content_hash, tsconfig + file-tree digest)` (`DEF-0036`); added `butterfly backend doctor|status`.
  - Measured external TS/JS evaluation (`.\.venv\Scripts\python.exe benchmarks\eval_ts_external.py --json`, `docs/evaluation/EXTERNAL_TS_EVALUATION.md`) across 4 MIT repositories (`zod`, `commander`, `got`, `hono`): **367 call sites** (`0.9449` held-out internal precision, `0.8000` held-out recall, **`0/67` unresolved over-claims**, `0` parse errors across `1,217` indexed files) and **51 commits** (`1.0000` held-out semantic accuracy `28/28`, `0.9804` overall `50/51`, `1.0000` evidence validity).
  - Verified full suite under branch coverage: `.\.venv\Scripts\python.exe -m coverage run --branch --source=butterfly -m unittest discover -s tests -t .` -> **Ran 247 tests in 131.722s, OK (skipped=1)**, total statement+branch coverage improved `79% -> 85%`.

- **Mission 4B (Runtime Evidence Import & Multi-Source Fusion Engine)**:
  - Implemented `butterfly/evidence.py` (`EVIDENCE_SCHEMA_VERSION = 1`, `auto` + 6 parsers: `native`, `otel`, `coverage-json`, `lcov`, `istanbul`, `service-deps`, bounded 16 MiB / 50,000 records / depth 32, path containment, secret attribute redaction, ANSI/bidi sanitization, snapshot compatibility classifier `MATCHED`/`PARTIALLY_MAPPED`/`STALE`/`UNVERIFIED`/`REJECTED`).
  - Implemented `butterfly/fusion.py` (`fuse_evidence`: strictly separated provenance classes without static confidence inflation, explicit `STALE`/`REJECTED` exclusion, runtime-only uncovered gap detection, static-vs-runtime conflict detection, per-test coverage context annotation).
  - Wired `butterfly evidence import|validate|list|inspect|status|clear` into `butterfly/cli.py`, integrated fusion into `butterfly/engine.py` (`document["evidence"]` + `document["fusion"]` + non-inflated finding `provenance`) and `butterfly/report.py` (`RUNTIME EVIDENCE & FUSION`).
  - Verified with `.\.venv\Scripts\python.exe -m compileall -q butterfly` + `.\.venv\Scripts\python.exe -m unittest tests.test_evidence_fusion tests.test_cli tests.test_impact tests.test_security -v` (**Ran 67 tests in 41.350s, OK (skipped=1)**).

- **Mission 4C (Multi-Repository Workspace Federation & Cross-Repo Propagation)**:
  - Implemented `butterfly/workspace.py` (`WorkspaceManifest`, strict relative path containment, per-repo `FactCache`, global `<repo_id>::<qualname>` identity isolation preventing symbol collisions across repositories, explicit cross-repo HTTP endpoint bridges including deferred `unmatched_http_consumers`, shared event topic bridges, package manifest `pyproject.toml`/`package.json` dependency bridges, explicit manifest contracts, and missing-required-repo `PARTIAL` completeness gate).
  - Exposed deferred `unmatched_http_consumers` cleanly on `BuildResult` in `butterfly/resolve.py` (without altering single-repo resolution semantics) and wired `butterfly workspace init|validate|status|index|analyze|graph` into `butterfly/cli.py`.
  - Added `tests/test_workspace.py` and verified with `.\.venv\Scripts\python.exe -m compileall -q butterfly` + `.\.venv\Scripts\python.exe -m unittest tests.test_workspace tests.test_polyglot_lab -v` (**Ran 4 tests in 8.349s, OK**).

- **Mission 4D (Architectural Governance, Evolution/History & Test Classification)**:
  - Implemented `butterfly/architecture.py` (strictly validated `.butterfly/architecture.json`, safe selector matching, `forbid_dependency`, `layer_order`, `service_isolation`, `public_api_only`, `no_cycles` via Tarjan SCC, `critical_module_guard`, baseline diffing `new`/`existing`/`resolved`) + `butterfly architecture check|diff|explain|cycles|report`.
  - Implemented `butterfly/evolution.py` (`analyze_evolution`, `symbol_history`, `FactCache`-backed bounded commit window, cross-file coupling/cycle trends, and `historical_correlation`-tagged co-changes) + `butterfly/gitutil.py::rev_list` + `butterfly history` / `butterfly evolution`.
  - Added `selection_class` (`direct`/`transitive`) to `butterfly/testimpact.py` and added `tests/test_architecture_evolution.py`.
  - Verified with `.\.venv\Scripts\python.exe -m compileall -q butterfly` + `.\.venv\Scripts\python.exe -m unittest tests.test_architecture_evolution -v` (**Ran 3 tests in 2.766s, OK**).

- **Mission 4E (Scale Optimization, 64-Mutant Campaign, 5k Fuzzing, Distributed Lab & Release Audit)**:
  - Compacted `Graph._out`/`_in` to tuples in `butterfly/model.py::finalize()` + deduplicated endpoint IDs in `add_edge`, reducing 1M-node chain peak memory (`benchmarks/scale_1m.py`) from **`929.2 MB` to `763.5 MB`** (`24.092s` build, `0.00050s` reverse BFS, `5.173s` SCC).
  - Created permanent multi-repo polyglot fixture `fixtures/butterfly-distributed-commerce-lab/` and `tests/test_distributed_lab.py` (Python SDK + FastAPI + EventBus + TypeScript `fetch` + architecture checks + stale evidence exclusion + missing required repo `--strict` exit `4`).
  - Expanded `benchmarks/mutate.py` from `32 -> 64` targeted mutants and strengthened tests (`M34`, `M51`, `M53`, `M56`, `M57`, `M64`) to achieve **64/64 (100.0%) KILLED** (`survived=0, timeout=0, error=0`).
  - Expanded `benchmarks/fuzz.py` with `evidence_workspace_arch` parser target (**5,000 executions in 1.133s, seed=20261127, 0 failures**).
  - Updated `docs/THREAT_MODEL.md`, `docs/sbom.cdx.json` (`v3`), `CHANGELOG.md`, `README.md`, `docs/engineering/{BLOCKERS,RELEASE_GATES,CONTINUATION}.md`, and `docs/BUTTERFLY_ENGINEERING_EXCELLENCE_REPORT.md`.
  - Final post-code-edit verification: `.\.venv\Scripts\python.exe -m compileall -q butterfly` (exit 0), `.\.venv\Scripts\python.exe -m coverage run --branch --source=butterfly -m unittest discover -s tests -t .` (**Ran 257 tests in 155.484s, OK (skipped=1)**, total statement+branch coverage **83%** across `8,959` stmts + `3,840` branches), `.\.venv\Scripts\python.exe benchmarks/fuzz.py --iterations 1000` (**5,000 runs, 0 failures**), `.\.venv\Scripts\python.exe benchmarks/bench.py` (`0.628s` cold / `0.470s` warm / `6.869s` 100k dense), `B-06` (`Linux/macOS CI`) explicitly `NOT_EXECUTED`.

## Checkpoint 8 — Mission 5 (Project Phoenix: Hardening, Evaluation, Red-Teaming & Release Prep)

- **TS/JS Recall Remediation (`987bd87`):** `ADAPTER_VERSION = "0.5.1"` — added nested `FunctionDeclaration` bindings, inline arrow/function-expr parameter locals, `PropertyAccessChain`/`CallChain`/`NonNullExpression` handling, batch budget `120` + split-retry, and guarded `resolveCallViaChecker` (`_by_path_line_name`, `_by_path_class_member`). `eval_ts_external.py` (`367` sites, `51` commits): held-out `got`/`hono` F1 **`0.8664 -> 0.9600`**, overall **`0.9632`**, **`unkFP = 0/67`**, commit `semAcc = 0.9804` (`held_out = 1.0000`).
- **Fresh Unseen 7-Repo Holdout (`eval_fresh.py`, `FRESH_EVALUATION.md`):** read-only clones under `.eval-corpus/fresh/` (`jinja`, `anyio`, `ky`, `ufo`, `immer`, `ofetch`, `marked`; frozen SHA-256 manifests). `eval_fresh.py --sites-only`: overall **`555` sites `P=0.9661, R=0.9415, F1=0.9536`**, **`0/89` unknown FPs**; `116` commits `semAcc=0.8534`, `evPath=1.0000`, `0` parse errors.
- **Subsystem Hardening & Separate Coverage Gates:** hardened `evidence.py`, `fusion.py`, `architecture.py`, `workspace.py`, and `cli.py` (`--strict-warn` + resolved violation explain); expanded tests to **`275` (`274` pass, `1` Windows symlink skip)** via `test_branch_completion.py`, `test_developer_journeys.py`, `test_ci_simulations.py`, `test_performance_retention.py`, and `test_security.py`. Measured **separate Statement `8,420/9,040 = 93.14%`** (`>=90%`) and **separate Branch `3,308/3,884 = 85.17%`** (`>=85%`).
- **106-Mutant Campaign, 2-Minute Sustained Fuzzing, Red-Team & Scale:** `benchmarks/mutate.py` **`106/106` (100.0%) KILLED** (`survived=0`); `benchmarks/fuzz.py --minutes 2.0 --iterations 600` **`78,750` executions in `120.011s`, `3.82 MB` peak, `0` failures**; red-team security suite (UNC/drive-relative/malicious `tsconfig.json` `plugins`/query-param & Bearer redaction) + CycloneDX `v4` SBOM; `scale_1m.py` 1M chain `763.5 MB` peak (`28.235s` build, `0.00029s` BFS, `5.455s` SCC); `eval_test_selection.py` (`2.45s`, `all_safe=true`, `mean_recall=1.0`, `mean_precision=1.0`); `scripts/flagship_demo.py`; `COMPETITIVE_AUDIT.md`; `python -m build --no-isolation` + `twine check dist/*` PASS.
- **GitHub CI Execution & Mission 5.1 Release Closure (`B-06` RESOLVED, `0.5.0b1`):**
  - Audited full Git history (`0` real credentials in reachable blobs), pushed `main` to private `https://github.com/aaryx/Butterfly.git`, caught and fixed Python 3.11 `shutil.rmtree(..., onerror=...)` (`tests/test_distributed_lab.py`), `core.autocrlf` index-no-op commit (`tests/test_discovery_git_engine.py`), and `package` CI optional TS backend setup. Run **`46059044910`** (`25460ee`) passed **8/8 jobs** across `ubuntu-latest`, `windows-latest`, and `macos-latest` (`py 3.11` & `3.13`), `benchmark smoke`, and `build sdist and wheel`.
  - Executed independent release-audit subagent pass and repaired all confirmed findings: removed `EdgeKind.DEFINES` from `schema_object_removed` (`impact.py`), eliminated untrusted `Path.cwd()` TS backend loading (`tsadapter.py`, `_ts_extractor.cjs`), propagated workspace blocking ambiguities/parse errors/unsupported code/truncation into `PARTIAL` (`workspace.py`), guarded OTel `code.lineno` + redacted URL/route secrets (`evidence.py`, `util.py`), bumped package to `0.5.0b1` (`pyproject.toml`, `butterfly/__init__.py`, `docs/sbom.cdx.json` `v5`, `test_cli.py`).
  - Executed full verification on `0.5.0b1`: `eval_fresh.py` full (`555` sites `P=0.9661, R=0.9415, F1=0.9536, unkFP=0/89`; `116` commits `semAcc=0.8534, evPath=1.0000, parseErr=0`); 30-min sustained fuzzing (`1,168,650` inputs in `1,803.307s`, `6.11 MB` peak, `0` failures) + `3,150`-input post-audit fuzz sanity (`0` failures); separate coverage **`93.35%` statement (`8,453/9,055`) & `85.42%` branch (`3,328/3,896`)** across `276` tests (`275` pass, `1` skip); **`106/106` (100.0%) KILLED** mutants; `scripts/flagship_demo.py` + README Quick Start verified against installed `butterfly 0.5.0b1` wheel & sdist.

## Checkpoint 11 — `0.5.0b2` Publication (GitHub prerelease + PyPI Trusted Publishing)

- **Final release consistency on `6ed49bebdcce1d67d22a8f080c5c3bd9ff1abcc4`** (local == `origin/main`, clean tree, CI run `46253851432` 8/8 jobs): rebuilt with `.\.venv\Scripts\python.exe -m build`, `twine check --strict` PASSED on both files, all `33` packaged `butterfly/*.py`/`*.cjs` files re-verified byte-identical to that commit in wheel and sdist, no packaged source absent from the commit. Wheel `197,439` B `618d55061aca4a137289df0e4e3bb17a5db7db2ba073ab4e8be0ff28bd8acec6`, sdist `274,632` B `464c58c43e09f86fba7cde05e48666c7da24f6b028019f5e68abc0d7eaa2f78a`.
- **Measured build reproducibility (new finding, DEF candidate):** three consecutive `python -m build` runs of the same commit produced three different digest pairs — `setuptools 84.2.1` embeds file mtimes. `SOURCE_DATE_EPOCH` makes the wheel reproducible, not the sdist. Consequence: digests are per-build and `SHA256SUMS.txt` on the release is authoritative. Fixing this is future work, not a change in this maintenance release.
- **GitHub prerelease** [`v0.5.0b2`](https://github.com/aaryx/Butterfly/releases/tag/v0.5.0b2) (`--prerelease`, annotated tag object `dbf00c86…` -> commit `6ed49be`), six assets (wheel, sdist, `SHA256SUMS.txt`, `sbom.cdx.json`, release provenance, release notes). GitHub's own asset digests matched the local SHA-256 values on upload. `v0.5.0b1` untouched (`66039f7b…`).
- **Publication defect found and repaired:** first dispatch [run `46255213462`](https://github.com/aaryx/Butterfly/actions/runs/46255213462) failed in `verify` with `manifest does not cover: [...whl, ...tar.gz]` — the gate parsed only GNU text mode (`<sha>  <name>`), while Windows `sha256sum` writes `<sha> *<name>`. The manifest was regenerated canonically and the gate now accepts either separator while still requiring a 64-hex digest matching the file exactly (commit `d8ad48c`, release tooling only, no packaged byte changed). No integrity check was relaxed.
- **Successful publish** [run `46255319369`](https://github.com/aaryx/Butterfly/actions/runs/46255319369): `verify release artifacts` + `publish to PyPI` both success, via the existing Trusted Publisher and `pypi` environment; no API token created.
- **Public verification:** PyPI `0.5.0b2` metadata shows all five corrected `Project-URL`s; `pip install --pre --upgrade butterfly-change-intelligence` upgraded `0.5.0b1 -> 0.5.0b2` in a clean venv, `pip install butterfly-change-intelligence==0.5.0b2` works, `butterfly --version` -> `butterfly 0.5.0b2`, `--help` lists `25` subcommands, README quick start reproduced (`PARTIAL`, `7` breakages, `check --strict` -> `4`, `check` -> `0`), SARIF now emits `informationUri https://github.com/aaryx/Butterfly`; files downloaded back from PyPI are byte-identical (`cmp`) to the GitHub release assets; PEP 740 attestation bundle present for both files (publisher `aaryx/Butterfly`, `publish-pypi.yml`, `pypi`).

## Checkpoint 10 — `0.5.0b2` Metadata and Release Maintenance

- **Metadata (`pyproject.toml`, `butterfly/__init__.py`, `butterfly/report.py`, `docs/sbom.cdx.json`, `tests/test_packaging.py`):**
  - `[project.urls]` replaced the non-existent `butterfly-tools/butterfly` links with `Homepage`/`Repository`/`Documentation`/`Issues`/`Changelog` against `https://github.com/aaryx/Butterfly`; the same origin was corrected in the SARIF driver `informationUri`. Both values were confirmed against live PyPI JSON (`0.5.0b1` still serves the three dead links, and `releases == ['0.5.0b1']`, so `0.5.0b2` is publishable). Version bumped to `0.5.0b2` in `pyproject.toml` + `butterfly/__init__.py`, SBOM to `version: 7`. New guards: `test_project_urls_point_at_the_real_repository`, `test_declared_version_matches_the_package`.
- **CI action runtime (`ci.yml`, `publish-pypi.yml`, `butterfly-pr.yml`):** Node.js 20-deprecated actions replaced after resolving each tag through the GitHub API and reading each `action.yml` (`using: node24`): `checkout` `v7.0.1` `3d3c42e5aac5ba805825da76410c181273ba90b1`, `setup-python` `v7.1.0` `6d4fd22b20465ccc0f7354476588e8df7c9ca0e0`, `upload-artifact` `v7.0.2` `cf430e030ddbb5b0abf93d22962f4752f3646cd9`, `download-artifact` `v8.0.2` `9000827ccba6bdab643e8b6fd33ac0654aef8333`, `codeql-action/upload-sarif` `v4.39.5` `915412ff23e8b7659517e607487dbeae018f2934`. Publishing inputs lost their stale defaults, are format-validated, require `release_tag == v<version>`, and cross-check `pyproject.toml` **and** `butterfly/__init__.py` before upload.
- **Test isolation defect found and fixed (`tests/support.py`):** `build_repo` copied ignored `.butterfly/index.json` and `cache.sqlite3` from the fixture into every scenario. After running the README quick start against the fixture in place, `tests.test_coverage_branches.SourceStoreDiscoveryAndInProcessCliTests` failed `2/4` (`impact --symbol app.target` → `E... no entity matches`, `explain IMPACT-0001` → `E_USAGE`). Cause fixed in the helper (generated artefacts deleted after the copy, tracked `workflows.json` kept), not in the assertions; re-verified green with a deliberately polluted fixture.
- **Verification on `93437bed6dd10ca6bd9fdab123a95d90e4889739`:**
  - `.\.venv\Scripts\python.exe -m coverage run --branch --source=butterfly -m unittest discover -s tests -t .` -> **`Ran 280 tests in 212.401s, OK (skipped=1)`**, coverage **`93.90%` statement (`8,517/9,070`)** / **`86.40%` branch (`3,373/3,904`)**.
  - `.\.venv\Scripts\python.exe benchmarks/mutate.py --json` -> **`106/106` KILLED** (`survived=0, timeout=0, error=0`, `502.8s` total).
  - `.\.venv\Scripts\python.exe -m build` + `twine check --strict dist/*.whl dist/*.tar.gz` -> both `PASSED`; wheel `197,439` B `7e0eaab3...`, sdist `274,597` B `6454ffce...`; all `33` packaged `butterfly/*.py`/`*.cjs` files byte-identical to `git show 93437be:<path>` in both distributions, with no packaged source absent from that commit.
  - Clean venvs outside the checkout: wheel and sdist both install, `butterfly --version` -> `butterfly 0.5.0b2`, `--help` lists `25` subcommands; README quick start reproduced (`PARTIAL`, `7` breakages, `2` blocking limitations, `check --strict` -> `4`, `check` -> `0`); TypeScript backend `ready version=ts-5.9.3` via `BUTTERFLY_TS_BACKEND`, cross-file edge resolved, status `COMPLETE`.
  - Multi-OS CI [`46250372442`](https://github.com/aaryx/Butterfly/actions/runs/46250372442) -> **8/8 jobs success**, `0` Node.js 20 deprecation annotations.

## Checkpoint 9 — Mission 5.2 (Public Beta Release Candidate Audit, `0.5.0b1`)

- **Task 1 & Task 2 Fixes (`butterfly/resolve.py`, `tests/test_typescript.py`, `tests/test_branch_completion.py`):**
  - Added canonical `_module_export_signature` hashing on `NodeKind.MODULE` so TypeScript/JS barrel re-export changes (`export { ... } from '...'`, `export * from '...'`, `export default ...`) emit deterministic `signature_changed` diffs (`FRESH-IMMER-010`, `FRESH-KY-002`); excluded `.github/` CI workflow YAML metadata from runtime `NodeKind.CONFIG_KEY` extraction (`FRESH-JINJA-001`) and populated `CONFIG_KEY` declaration path locations.
  - Added targeted unit & TS integration tests for `_resolve_ts_checker_target` (`ts_typechecker`), `_follow_export`, `_resolve_module_chain`, `_resolve_nested_definition`, and `_resolve_instance_attr_chain`, bringing `butterfly/resolve.py` from `88.24%/79.25%` up to **`92.03%` statement (`1,235/1,342`) / `84.57%` branch (`614/726`)** (`_resolve_ts_checker_target` 100%).
- **Task 3 Final-Revision Adversarial Verification (on frozen `0.5.0b1` source):**
  - `.\.venv\Scripts\python.exe -m compileall -q butterfly` (exit `0`).
  - `.\.venv\Scripts\python.exe -m coverage run --branch --source=butterfly -m unittest discover -s tests -t .` -> **`Ran 278 tests in 182.286s, OK (skipped=1)`**, separate coverage **`93.90%` statement (`8,517/9,070`)** & **`86.40%` branch (`3,373/3,904`)**.
  - `.\.venv\Scripts\python.exe benchmarks/mutate.py` -> **`106/106` (100.0%) KILLED** (`survived=0, timeout=0, error=0`).
  - `.\.venv\Scripts\python.exe benchmarks/fuzz.py --minutes 30 --iterations 600 --corpus-dir .butterfly-fuzz-crashes --json` -> **`1,285,200` executions across `408` rounds in `1,802.689s` (`seed=20261127`, peak `6.42 MB`, `0` failures)**.
  - `eval_external.py --call-sites-only` (`320` sites `F1=0.9774`), `eval_ts_external.py --sites-only` (`367` sites `F1=0.9632`, `0/67` unkFP), `eval_test_selection.py` (`all_safe=true`, `1.0`), `eval_fresh.py` (`555` sites `F1=0.9536`, `0/89` unkFP; `116` commits untouched `0.8534`, post-remediation **`semAcc=0.8793, noop=21/27, fileR=0.8365, evPath=1.0000, parseErr=0`**).
- **Task 4, 5 & 6 Packaging, Privacy & Launch Readiness:**
  - Read-only history privacy scan (`29` commits total: `27` personal author email, `2` maintainer placeholder; `0` real credentials/keys); cleaned `D:/Project/...` Windows paths from tracked docs (`BLOCKERS.md`, `SKILL_INVENTORY.md`); updated `README.md` (Mermaid architecture, 2-min install, Py/Node compatibility matrix, no-proof disclaimers, report-only CI rollout guidance), `SECURITY.md`, `.github/workflows/butterfly-pr.yml`, `.github/ISSUE_TEMPLATE/beta_feedback.md`, `docs/sbom.cdx.json` (`v6`), `docs/RELEASE_NOTES_0.5.0b1.md`, `docs/LAUNCH_MATERIALS_0.5.0b1.md`, `docs/RELEASE_PROVENANCE_0.5.0b1.json`.
  - Clean build + `twine check dist/*` PASS: `butterfly_change_intelligence-0.5.0b1-py3-none-any.whl` (`197,140` B, SHA-256 `9999BB98...`) & `butterfly_change_intelligence-0.5.0b1.tar.gz` (`273,771` B, SHA-256 `ACA93DE6...`), clean-venv wheel + sdist installs outside checkout, `flagship_demo.py`, upgrade reinstall check, and PyPI `butterfly-change-intelligence` unclaimed (`404`) all verified.
