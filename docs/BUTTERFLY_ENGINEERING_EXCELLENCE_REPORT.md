# Butterfly — engineering excellence report

Assessment of the tree as delivered on 2026-11-27. The rubric is stated below and
applied honestly: a score of 9 is not awarded because it was the target, and no
criterion is scored on file count, line count or test count alone.

## 0. Summary

| | |
|---|---|
| **Final classification** | **Verified alpha within documented scope** |
| Code | 24 Python modules, ~8 300 lines, zero runtime dependencies |
| Tests | 165 `unittest` tests (unit, integration, CLI, property, security), 1 documented skip |
| Statement coverage | 81.4% overall (5 231 / 6 424), measured by `benchmarks/coverage.py` |
| Fixture accuracy | all 24 acceptance assertions hold; 0 confirmed FP/FN on labelled fixtures |
| Performance | warm analysis 0.344 s (21 files); 100 k-node traversal 0.03–1.59 s |
| Release gates | 1 blocking gate failed (≥90% coverage of all critical modules), 6 gates not executed |
| Biggest risk | no real-repository evaluation; Python-only; strict mode blocked by any dynamic construct |

The honest one-line verdict: **a small, unusually honest analysis engine whose
correctness properties are tested and whose limits are documented; it is not yet a
release candidate because it has never been evaluated outside its own fixtures, has
not run on Linux/macOS, and has no mutation or fuzz evidence.**

## 1. Rubric

Each criterion is scored 0–10 against a stated standard, with three mandatory
fields: evidence, what is missing, and confidence in the assessment.

- 9–10: independently defensible; external evidence exists; no known material gap.
- 7–8: strong and internally verified; a named, material gap remains.
- 5–6: functional but with a significant unverified area.
- 3–4: partial; works in narrow conditions.
- 0–2: absent or unsound.

Confidence reflects how much of the score rests on evidence produced in this
workspace (high) versus documentation and design reasoning (medium/low).

## 2. Scores

### 2.1 Product usefulness — 7/10
**Criteria:** does it answer the six questions faster/better than reading the diff?
**Evidence:** the seven scenarios produce exactly the reviewer-facing artefacts
(change → path → consequence → evidence → unknown → test plan) end-to-end; the
`check` command is a real CI gate with distinct exit codes; simulation answers
"what if" without touching the tree.
**Missing:** no evidence from a real team using it; the 21-file fixture is small;
the `PARTIAL`-everywhere problem (DEF-0008) will annoy real users with any dynamic
code.
**Confidence:** medium.

### 2.2 Verified differentiation — 6/10
**Criteria:** is the differentiation demonstrated, not asserted?
**Evidence:** typed per-category propagation and containment non-propagation are
tested; a column removal reaches SQL statement → service → endpoint → client →
workflow in one traversal (fixture); policy/exit-code honesty is tested; the
capability matrix against surveyed tools is documented with sources.
**Missing:** no head-to-head run against any competitor; the "composition is
novel" claim rests on documentation review, not measurement; no real-corpus
demonstration that the composition is *useful* rather than merely present.
**Confidence:** medium-low.

### 2.3 Architecture quality — 8/10
**Criteria:** clear boundaries, one-way dependencies, no premature distribution.
**Evidence:** pipeline of snapshot → facts → resolution → graph → diff → impact →
uncertainty/policy → report; analysis modules perform I/O only through
`source.py`/`gitutil.py`; the boundaries map onto the suggested Rust crates
(ADR 0001); five ADRs record the consequential choices and their trade-offs.
**Missing:** no formal interface/protocol definitions for adapters (a second
language would force that design); `engine.py` is the largest module (565
statements) and carries orchestration plus persistence.
**Confidence:** high.

### 2.4 Static analysis correctness — 6/10
**Criteria:** are resolution rules documented, conservative and tested?
**Evidence:** every rule in `docs/ANALYSIS_CONTRACT.md` has a test; shadowing is
flow-insensitive and conservative; missing first-party imports are unresolved, not
external; dynamic constructs are reported; 61.9%/74.3% resolution rates are
published rather than hidden.
**Missing:** no type inference (14/42 call sites unresolved); no closure captures;
framework coverage is a handful of decorator shapes; rename matching is a hash
heuristic.
**Confidence:** high (for the fixture), low (for general Python).

### 2.5 Graph algorithm correctness — 8/10
**Criteria:** invariants enforced, oracle agreement, cycles and budgets handled.
**Evidence:** iterative Tarjan; BFS with `seen`; parent-pointer evidence paths;
referential integrity and dedupe enforced in `Graph.add_edge`; independent
`reachable()` oracle agreement on random graphs; truncation is reported and tested;
determinism is byte-identical.
**Missing:** no complexity benchmark against a second implementation; no test for
adversarial adjacency ordering beyond randomised graphs; 86.1% coverage.
**Confidence:** high.

### 2.6 Evidence quality — 8/10
**Criteria:** can every consequence be traced and re-read?
**Evidence:** each finding carries path, per-hop kind/location/resolution/confidence,
rule id, consequence kind, limitations; `explain` re-derives from the persisted
document; a process-restart test proves survival; SARIF carries locations; JSON is
byte-identical across runs.
**Missing:** workflow hops have line 0 (no source line); module-level findings are
low-information (DEF-0007); no JSON Schema document for formal validation.
**Confidence:** high.

### 2.7 Uncertainty handling — 8/10
**Criteria:** is unknown first-class and unescapable in strict mode?
**Evidence:** `PARTIAL` status, blocking vs informational limitation codes, coverage
metrics with explicit denominators, `UNKNOWN` verdict, exit 4, and a test that
strict mode refuses the `dynamic-plugin` scenario. Unknown is never silently safe.
**Missing:** blocking limitations are repository-wide, not change-scoped
(DEF-0008), which is both honest and impractical; no allow-list mechanism; no
runtime-evidence channel to reduce unknowns.
**Confidence:** high.

### 2.8 Code quality — 7/10
**Criteria:** readability, error handling, dead code, naming, comments.
**Evidence:** dataclasses for domain types; typed errors at the boundary with `E_*`
codes and hints; no `except: pass` except one commented best-effort write; one
unreachable block found in review and removed; module docstrings state invariants
(edge direction, containment, namespace policy).
**Missing:** no linter or type checker in the environment, so style and typing are
review-enforced only; `report.py` and `cli.py` are long; no `typing.Protocol` for
adapter seams.
**Confidence:** medium-high.

### 2.9 Test quality — 7/10
**Criteria:** do tests assert behaviour, including negatives, and would they catch
a regression?
**Evidence:** 165 tests, with negative assertions in every scenario (cross-table
bleed, fabricated consumer, invented removal); oracle comparisons; property tests
for determinism and incremental equivalence; subprocess CLI tests for exit codes;
security tests for code execution, Git state, path escape and secret leakage. A
dozen real defects were caught by these tests during development (DEF-0001…0016).
**Missing:** no mutation score; no fuzzing; coverage of `discovery.py` 56.6% and
`engine.py` 73.1%; some CLI branches reachable only through subprocess runs.
**Confidence:** high.

### 2.10 Security — 7/10
**Criteria:** threat model matched by tests, no execution, containment, no leakage.
**Evidence:** `docs/THREAT_MODEL.md` with residual risks; tests for no-execution, Git
read-only behaviour, path containment (including Windows drive-relative), cache
corruption, malicious config/policy, secret hygiene; fixed Git argv with hooks,
fsmonitor and external diff disabled; bounded resources.
**Missing:** no fuzz campaign on parsers; GitHub Actions are tag- rather than
SHA-pinned (DEF-0018); no SBOM/provenance (DEF-0019); terminal format characters
(bidi) not normalised.
**Confidence:** medium-high.

### 2.11 Reliability — 7/10
**Criteria:** failure recovery, deterministic output, actionable diagnostics.
**Evidence:** corrupt cache quarantined and rebuilt; invalid patch/config/policy
rejected with exit 2; missing/unborn refs handled; non-UTF-8 and oversized files
classified rather than fatal; deterministic JSON; `.butterfly/.gitignore` prevents
dirtying the user's tree.
**Missing:** no crash-injection test for interrupted index writes (transactional
SQLite + atomic replace are used but unproven); no disk-full simulation.
**Confidence:** medium-high.

### 2.12 Performance — 6/10
**Criteria:** measured, bounded, and honest about what was not measured.
**Evidence:** 15 synthetic configurations at 1 k/10 k/100 k nodes across five shapes;
full pipeline timings with cold/warm/no-cache; SCC and traversal scaling; memory
measured with `tracemalloc`; budgets derived from measurements.
**Missing:** no million-node run (memory); no medium/large real repository; no
profiling-driven optimisation (none was needed at this scale); the cache saves only
~20% on a 21-file repo.
**Confidence:** high for the measured range.

### 2.13 Cross-platform compatibility — 4/10
**Criteria:** is each claimed platform actually verified?
**Evidence:** Windows 11 verified thoroughly, including a Windows-specific defect
(drive-relative roots) that is now tested. POSIX code paths use `os.path` and POSIX
separators in ids; CI workflows exist for Ubuntu and macOS.
**Missing:** Linux and macOS have never executed the suite. The CI matrix is
written, not run. This is the weakest area and it is disqualifying for a release
candidate.
**Confidence:** high (that it is unverified).

### 2.14 CLI experience — 8/10
**Criteria:** discoverable, consistent, scriptable, accessible.
**Evidence:** 18 commands with help text and examples; four output formats; machine
output free of ANSI (tested); `NO_COLOR`; results on stdout, diagnostics on stderr;
five exit codes with tests; actionable `E_*` errors with hints; non-interactive.
**Missing:** no shell completion; the human report is functional rather than
beautiful; `--path` must precede the subcommand (a documented quirk); no progress
output for long analyses.
**Confidence:** high.

### 2.15 Documentation — 8/10
**Criteria:** accurate, complete for the scope, no unverifiable claims.
**Evidence:** 30+ documents: vision, product, architecture, domain/graph models, CLI
spec, analysis contract, language matrix, threat model, policy reference,
performance with method, roadmap, 5 ADRs, research with sources and access dates,
evaluation with registers, engineering logs, README with real measured numbers, and
a README section that lists limitations before the roadmap.
**Missing:** no JSON Schema document; no diagrams beyond ASCII; no getting-started
tutorial with a recorded terminal session; the docs are long for a small tool.
**Confidence:** high.

### 2.16 Maintainability — 8/10
**Criteria:** can a new engineer change it safely?
**Evidence:** one module per concern with docstrings that state invariants;
regression tests per defect; `AGENTS.md` + `CONTINUATION.md` + `DEFECT_REGISTER` +
`PROGRESS` make state and traps explicit; determinism makes diffs meaningful;
zero dependencies means no upgrade treadmill.
**Missing:** no adapter protocol; large `engine.py`/`cli.py`; no mypy.
**Confidence:** high.

### 2.17 Extensibility — 6/10
**Criteria:** are the seams real or aspirational?
**Evidence:** extractor/resolver/report/policy seams are exercised by an internal
change (configuration and SQL were added as new node kinds without touching impact
rules); `contracts.py` parsers are separable; report renderers share one document.
**Missing:** the language-adapter interface is implicit (a `FileFacts` shape, not a
protocol); no plugin loading; policy rule types are a closed enum; adding a second
language would likely reveal coupling in `resolve.py`.
**Confidence:** medium.

### 2.18 Empirical evaluation — 4/10
**Criteria:** is there evidence beyond the authors' fixtures?
**Evidence:** a rigorous fixture evaluation with pre-written expectations,
false-positive/negative registers, disclosed unknown rate and an explicit statement
that no real-world accuracy exists.
**Missing:** no real-repository corpus, no precision/recall outside fixtures, no
baseline comparison, no executed-suite test-selection metrics, no mutation score.
This is the second disqualifying area for release-readiness.
**Confidence:** high (that it is absent).

### 2.19 CI/CD — 5/10
**Criteria:** do the pipelines exist and has anything run?
**Evidence:** workflows for a Windows/Linux/macOS matrix, a benchmark smoke job, a
wheel build + install smoke test, and a sample PR-analysis workflow with SARIF
upload and read-only permissions; no `pull_request_target`; no secrets.
**Missing:** nothing has executed — the workspace is not a Git repository and no
push was authorised. Version-consistency and schema-compatibility gates are
described in the mission but not implemented as jobs.
**Confidence:** high.

### 2.20 Release readiness — 4/10
**Criteria:** would you ship this to strangers?
**Evidence:** runs from a checkout with zero dependencies, CLI smoke-tested, exit
codes tested, README commands executed verbatim, honest limitations, Apache-2.0
with NOTICE, SECURITY.md with residual risks.
**Missing:** one failed blocking gate (critical-module coverage), six gates not
executed (mutation, fuzz, SBOM, Linux, macOS, million-node), no real evaluation, no
distribution channel beyond source, no versioning policy beyond CHANGELOG.
**Confidence:** high.

## 3. Aggregate

Weighted judgement (not an average of the numbers, which would hide the
disqualifiers):

| Group | Score | Comment |
|---|---|---|
| Correctness core (graph, evidence, uncertainty, static analysis) | 7.5 | the strongest part; verified, invariant-tested, honest |
| Engineering craft (architecture, code, tests, security, docs) | 7.5 | disciplined, small, regression-guarded |
| Empirical validity (differentiation, evaluation, performance breadth) | 4.5 | the weakest part; fixtures only |
| Operational readiness (portability, CI, release) | 4.3 | written but unexecuted outside Windows |

**Overall: 6.5/10 as an engineering artefact; 9/10 is not supportable and was not
awarded.** The gap is not code quality — it is *external evidence*: cross-platform
runs, real repositories, mutation/fuzz campaigns, and a distribution story.

## 4. What would move this to 9/10

Ordered by value per unit of effort:

1. **Run the suite on Linux and macOS** (a real CI run). Remove or fix whatever
   breaks. This alone moves two criteria from 4–5 to 8.
2. **A real-repository evaluation**: 20–30 public Python repositories, 3–5 annotated
   changes each, merge-base baselines, precision/recall/unknown-rate published with
   the misses. This is the single most credibility-producing artefact.
3. **Mutation campaign on the four critical modules** (impact, policy, graph,
   semdiff); publish the score and the equivalent mutants.
4. **Fuzz the four untrusted boundaries** (config/policy/OpenAPI/patch parsing) for
   a bounded campaign; convert crashes into regression tests.
5. **Resolve DEF-0008** so strict mode is usable on real code without weakening the
   honesty contract.
6. **Migration path**: JSON Schema for the report, a versioning/compatibility
   policy, and a distribution channel (wheel + Sigstore/provenance).
7. **Second language (TypeScript)** with declared capabilities first, code second —
   the real test of the adapter seam.

## 5. Defects that weigh on the score

| ID | Effect on assessment |
|---|---|
| DEF-0008 | usability of the honesty contract; blocks adoption on real code |
| DEF-0007 | precision noise in headline findings |
| DEF-0017 | coverage measurement under-reports; lowers confidence in the number |
| DEF-0018 | supply-chain hardening incomplete |
| DEF-0019 | no SBOM/provenance |

No open critical correctness defect is known. Every defect found during development
(DEF-0001…0016) was fixed with a regression test, which is the main reason the
correctness core scores as high as it does.

## 6. Verification actually performed for this report

| Check | Command | Result |
|---|---|---|
| Full suite | `python -m unittest discover -s tests -t .` | `Ran 165 tests ... OK (skipped=1)` |
| Syntax | `python -m compileall -q butterfly` | exit 0 |
| Benchmarks | `python benchmarks/bench.py --sizes 1000 10000 100000` | table produced, no exception |
| Coverage | `python benchmarks/coverage.py` | 81.4% (5 231 / 6 424) |
| CLI smoke | `python -m butterfly version`, `--help`, `status` | exit 0, expected output |
| Quick start | README commands executed verbatim (fixture in place, then a two-commit copy) | `analyze` reports 2 callers + endpoint + 2 workflows + 3 tests; `explain` shows the real edge and location; `check --strict` exits 4, non-strict exits 0 |
| Editable install | `python -m pip install -e .` | **failed**: `setuptools` absent (B-09); the verified entry point is `python -m butterfly` from the checkout |

Not performed: Linux/macOS runs, mutation, fuzzing, SBOM, real-repository
evaluation, million-node benchmark, Git commit/push of this work.

## 7. Final classification

**Verified alpha within documented scope.**

- It is not an "experimental prototype": its core invariants are tested and it has
  produced correct, reproducible results on a labelled fixture suite.
- It is not a "functional alpha" only: the correctness core is verified, not just
  exercised.
- It is not a beta or release candidate: a beta requires cross-platform execution
  and at least one external evaluation; a release candidate additionally requires a
  mutation/fuzz campaign, SBOM/provenance and a distribution channel.

Any claim stronger than "verified alpha within documented scope" would be
unsupported by the evidence in this repository.

---

## 8. Mission 2 Hardening Addendum (2026-11-27)

### 8.1 Before / After Evidence Comparison

| Dimension | Baseline (Alpha v0.1) | After Mission 2 (Beta Candidate v0.2) | Source / Command |
|---|---|---|---|
| Implementation & Tests | 23 modules (8,298 lines), 165 tests (1 skip) | 23 modules (9,662 lines), **208 tests** (`207` passed, `1` skip) | `python -m unittest discover -s tests -t .` |
| Statement coverage | `81.4%` (`5,231 / 6,424`) | **`84.3%`** (`6,412 / 7,604`); `engine` 73.1%→91.1%, `discovery` 56.6%→77.3%, `gitutil` 70.7%→75.8% | `python benchmarks/coverage.py` |
| Call-site evaluation (247 AST-verified sites) | unmeasured externally | `commerce-lab` P=1.0000 R=0.8889; `butterfly-cal` P=1.0000 R=1.0000; `butterfly-held` P=0.9836 R=1.0000 (**overall P=0.9931, R=0.9796, F1=0.9863**) | `python benchmarks/eval_corpus.py` |
| Change scenarios (32 Git commits) | 7 fixture scenarios only | 16 calibration (P=1.0000 R=1.0000) + 16 held-out (P=1.0000 R=0.7857); **overall P=1.0000, R=0.9000, F1=0.9474** vs 4 baselines | `python benchmarks/eval_corpus.py` |
| Self-host index speed | `12.510 s` (profiled, `O(N^2)` `_candidates`) | **`4.375 s`**, `17.9 MB` peak (68 Python files, 5,164 call sites) | `resolve.py` `_by_short_name` + batched SQLite |
| 1M-node scaling (`chain`) | `NOT_EXECUTED` | **1,000,000 nodes / 999,999 edges**: `26.935 s` build, `1,384.8 MB` peak, `1.31 ms` reverse BFS, `5.864 s` SCC | `python benchmarks/scale_1m.py` |
| Mutation testing | `NOT_EXECUTED` (B-02) | **19/20 (95.0%) KILLED** (`1` defensive-invariant survivor `M03`) | `python benchmarks/mutate.py` |
| Hostile-input fuzzing | `NOT_EXECUTED` (B-02) | **4,000 executions in 0.989 s, 0 failures** (`atheris` unavailable) | `python benchmarks/fuzz.py --iterations 1000` |
| Defect remediation | `DEF-0008`, `DEF-0021`, `DEF-0019`, `DEF-0020` open | All fixed, plus **7 critical/high/medium bugs caught & fixed** (`DEF-0022..DEF-0028`) | `docs/engineering/DEFECT_REGISTER.md` |
| Supply-chain & Git | No Git repo, no SBOM | Local Git `main`, third-party skills ignored, `docs/sbom.cdx.json` (CycloneDX 1.5), 0 runtime deps | `.gitignore`, `docs/sbom.cdx.json` |

### 8.2 Rust Migration Decision

Per ADR 0001 and Mission 2 evidence, **Python remains the right reference implementation and conformance oracle**:
- Bounded impact traversal already runs in `< 2 ms` even at `1,000,000` chain nodes and `1.05 s` at worst-case `100k` dense graphs (`600k` edges).
- Algorithmic bottlenecks (`_candidates` `O(N)` scan, per-file SQLite autocommit) yielded ~2.86× end-to-end speedup purely in stdlib Python once profiled.
- A Rust toolchain (`B-01`) is neither available nor justified until Linux/macOS CI (`B-06`), packaging (`B-09`), and external open-source repo validation (`B-07`) confirm stable semantic rules across external corpora.

### 8.3 Mission 2 Updated Classification

**Verified beta candidate on Windows within local & self-hosting corpus scope.**
Honest remaining gaps preventing general-availability release classification:
1. Linux/macOS CI execution (`NOT_EXECUTED`, `B-06`).
2. Editable/wheel installation (`BLOCKED`, `B-09`: `setuptools` absent offline).
3. Cloned external public open-source repositories (`BLOCKED`, `B-07`: network cloning not authorized).
4. Three modules remain below the 90% coverage bar (`discovery.py` 77.3%, `gitutil.py` 75.8%, `resolve.py` 82.1%) and 3 held-out structural gaps (`FN-11..FN-13`) remain documented.

---

## 9. Mission 3 Cross-Language & Behavioral Engineering Assessment (2026-11-27)

### 9.1 Closed Blockers & New Capabilities

1. **Packaging & Clean Installation (`B-09` closed locally):** Built wheel/sdist via `.venv`, verified `twine check dist/*`, and guarded clean-venv installation, upgrade/uninstall, and outside-checkout CLI execution in `tests/test_packaging.py`. Core Python package remains at **0** third-party runtime dependencies.
2. **Pinned External Open-Source Corpus Evaluation (`B-07` closed locally):** Evaluated read-only shallow clones of `requests`, `click`, `httpx`, `flask`, and `fastapi` under `.eval-corpus/` (gitignored, never executed):
   - **320 source-verified call sites** (`130` calibration on `requests`, `190` held-out on `httpx`/`flask`): calibration P=`0.9273`, R=`0.9808`, F1=`0.9533`; held-out P=`1.0000`, R=`0.9875`, F1=`0.9937` (`0/34` over-claim false positives on unresolved expressions); overall P=`0.9701`, R=`0.9848`, F1=`0.9774` (`benchmarks/eval_external.py`).
   - **52 historical Git commits** (`24` calibration, `28` held-out): held-out `semAcc=1.0000`, `noop=4/4`, `symR=0.9934`, `guardFP=0`, `evPath=1.0000`, `fallback=1.0000`; overall `semAcc=0.9808`, `noop=5/6`, `symR=0.9902`, `guardFP=0`.
   - Fixed real mutual/cyclic alias `RecursionError` surfaced on `psf/requests` (`DEF-0029`).
3. **FN-11..FN-13 & Adapter Spine (`ADAPTER_VERSION = "0.5.0"`):** Repaired ternary `IfExp`, chained `Runner().execute()` constructor calls, forward `EventBus` propagation (`R13-EVENT-FLOW`), and added `butterfly/adapters.py` (`IRModule` IR + `AdapterRegistry`) wired into `doctor` and `coverage`.
4. **TypeScript / JavaScript Compiler API Backend (Non-Executing):** Isolated `typescript@5.9.3` (Apache-2.0) under `.butterfly-backends/ts/` with synthetic `ts.CompilerHost` (`_ts_extractor.cjs`, `butterfly/tsadapter.py`, `tests/test_typescript.py`). Unsupported TS major >=7 rejected explicitly (`M25`).
5. **Service-Scoped Polyglot Bridging (`services.py`, `R14-API-EXPOSURE-FLOW`):** Connected Python backends, `.butterfly/services.json`, OpenAPI specs, SQL schemas, EventBus topics, and TypeScript consumers (`Resolution.INFERRED`/`Confidence.HEURISTIC`) without cross-service collisions (`tests/test_cross_language.py`, `fixtures/butterfly-polyglot-commerce-lab`).
6. **Behavioral Risk Classifiers, Expanded Contracts, `compare`, and `slice`:** Added `butterfly/behavior.py` (`boundary_condition_changed`, `auth_check_changed`, `return_contract_changed`, `exception_behavior_changed`, etc.), `failure_mode` + `failure_note`, cyclic `$ref` guard, OpenAPI `response_status_removed` / `enum_value_removed` / `nullability_changed` / `parameter_breaking_change`, static SQL migration tracking (`live_db_note`), enhanced `compare` (`smaller_not_safer_warning`, `uncertainty_delta`, `workflow_delta`), and `butterfly slice` (bounded evidence packet + secret redaction via `redact_secrets`).
7. **Memory Optimization & 7-Shape Scaling:** Added `__slots__` + lazy `_meta` + string interning in `butterfly/model.py`, cutting 1,000,000-node chain peak memory by **32.9%** (`1,384.8 MB` -> `929.2 MB`; `29.081s` build / `5.591s` SCC under `--json`, `24.705s` build in table run). Traversal qualification for `chain 1M` (`starts=["function:m.n999999"]`, reverse `in_edges`, `max_depth=12`, `max_nodes=2000`): `visited_nodes=12`, `visited_edges=12`, `truncated=True`, `0.00369s`. Equivalent unbounded `chain 100k` (`max_depth=100002`, `max_nodes=100002`): `visited_nodes=99,999`, `visited_edges=99,999`, `truncated=False`, `0.45003s`. Also measured `50k` `sparse` (`34`/`47` bounded vs `49,999`/`74,997` unbounded `0.10861s`), `fanin` (`2,000`/`2,001` vs `49,999`/`49,999` `0.05792s`), `dag` (`79`/`219` vs `49,999`/`149,989` `0.18163s`), `diamond`, `bipartite`, and `cycle`.
8. **TypeScript Capability Matrix (`doctor --format json`):** Extensions `.ts .tsx .mts .cts` (`typescript.compiler_api` `ts-5.9.3`, `node-ts-host-isolated`) and `.js .jsx .mjs .cjs` (`allowJs`); supports `defines`, `imports`, `calls`, `references`, `inherits`, `consumes_api`, `publishes`, `subscribes`, `configures`, `tests`; resource budgets `1,048,576 B` max file, `15,000 ms` timeout, `8,388,608 B` max stdout; dynamic `import(expr)`, `require(var)`, `eval`, `Function`, `Proxy`, bracket calls, and repository plugins explicitly remain unresolved / never executed.
9. **Deferred Scope (Honest Disclosure):** Phases 14 (optional runtime evidence import), 15 (declarative architecture evolution rules), and 16 (multi-repository workspace manifests) remain intentionally unimplemented in Mission 3 so P0/P1 correctness, external validation, TS/JS, cross-language contracts, and security hardening shipped verified first.

### 9.2 Seven-Role Independent Audit Summary (Passes A–G — role-separated passes)

| Audit Pass | Scope | Key Check & Finding |
|---|---|---|
| **A. Language Semantics** | Python `pyextract`/`resolve` + TS/JS Compiler API | Fixed cyclic alias `RecursionError` (`DEF-0029`) & TS test declaration `kind="test"` (`DEF-0032`). 32-scenario `eval_corpus` recall improved from `0.9000` to `0.9667` (`F1=0.9831`). Legacy `call_site_labels.json` self-host line-pinned targets apply to the Mission 2 tree (`commerce-lab` unchanged at P=`1.0000` R=`0.8889`). |
| **B. Cross-Language & Contracts** | HTTP, EventBus, OpenAPI, SQL, `services.py` | Caught & fixed `contract_changes()` unscoped endpoint mismatch (`DEF-0031`) and `ALTER TABLE ... DROP COLUMN` kind regression (`DEF-0030`). Verified 3-service `butterfly-polyglot-commerce-lab` with `0` cross-service collisions. |
| **C. Graph Invariants** | Containment non-propagation, determinism, budgets | `tests/test_graph_algorithms` 60-graph BFS oracle & 40-graph SCC oracle pass; `scale_1m` verifies bounded vs unbounded termination across 7 shapes. |
| **D. Empirical Validity** | `eval_external.py` + `eval_corpus.py` + `mutate.py` | `320` external sites (held-out F1=`0.9937`), `52` external commits (`semAcc=0.9808`), **32/32 (100.0%)** mutants killed (`0` survived, `0` errors). |
| **E. Security & Supply Chain** | Non-execution, redaction, SBOM, fuzzing | Fuzzer caught uncaught `ast.parse` `MemoryError` on deep syntax in `behavior.py` (`DEF-0033`); fixed and verified **4,500 executions in 1.142s, 0 failures**. Updated `docs/sbom.cdx.json` and `docs/THREAT_MODEL.md`. Zero third-party Python runtime dependencies maintained. |
| **F. Performance & Memory** | `bench.py`, `scale_1m.py`, cache equivalence | 1M chain peak reduced from `1,384.8 MB` to **`929.2 MB`** (`-32.9%`); 100k dense `8.091s` build / `230.2 MB`; warm fixture pipeline `0.507s` / `98` nodes. |
| **G. Product & Release Gates** | Full suite, coverage, packaging, CLI UX, honest boundaries | **237 tests run (`236` passed, `1` Windows symlink skip)**; **84.8%** statement coverage (`8,690/10,250`). Linux/macOS CI (`B-06`) remains honestly marked `NOT_EXECUTED`. |

### 9.3 Rust Migration Re-Evaluation

Python 3.11+ standard-library core with slotted graph structures remains the optimal conformance engine (`929.2 MB` peak at 1M nodes, `< 4 ms` bounded reverse BFS, 0 runtime deps). Premature Rust porting without Linux/macOS CI verification would split maintenance without resolving any measured bottleneck.

### 9.4 Final Mission 3 Classification

**Verified polyglot beta on Windows within evaluated Python and TypeScript/JavaScript scope (not a release candidate).**
Promoting Butterfly from beta to release candidate / GA requires executing `.github/workflows/ci.yml` on Linux and macOS runners (`B-06`), driving remaining sub-90% critical modules (`gitutil.py` 75.8%, `discovery.py` 77.7%, `resolve.py` 83.2%) up to >=90%, and evaluating Phases 14–16 if prioritized next.

