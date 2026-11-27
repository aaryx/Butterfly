# Release gates

Evaluated against the final source tree on 2026-11-27. Statuses: `PASSED`,
`FAILED`, `PARTIAL`, `NOT_EXECUTED`, `BLOCKED`. **A gate that could not be executed
is never marked PASSED.**

## 1. Correctness

| Gate | Result | Evidence |
|---|---|---|
| All mandatory supported fixtures pass | **PASSED** | 165 tests, 0 failures (`python -m unittest discover -s tests -t .`) |
| Graph reachability matches an independent implementation | **PASSED** | `test_graph_algorithms.OracleTests` (random graphs, exact agreement) |
| Incremental analysis matches full rebuild | **PASSED** | `test_properties.IncrementalEditSequenceTests`, `test_scenarios.ScenarioNineIncremental` |
| Semantic changes mapped for supported cases | **PASSED** | `test_semdiff` (15 tests), 7 scenarios |
| No unresolved dependency silently treated as safe | **PASSED** | `test_scenarios.ScenarioFiveDynamic` (exit 4 with `--strict`), `test_impact.test_every_finding_has_evidence_or_explicit_unknown` |
| Every consequential finding has evidence or an explicit unknown | **PASSED** | `test_properties.ReportInvariantTests` |

## 2. Reliability

| Gate | Result | Evidence |
|---|---|---|
| No unexplained failing tests | **PASSED** | 165/165; 1 skip documented (symlink creation needs Windows privilege) |
| No silent operational failure | **PASSED** | every error path returns a typed `E_*` code; internal errors exit 3 with a traceback hint |
| Corrupt cache recovery verified | **PASSED** | `test_store.CorruptionTests` (quarantine + rebuild) |
| Interrupted writes do not publish inconsistent state | **PARTIAL** | SQLite transaction + atomic JSON replace are used, but no crash-injection test exists |
| Invalid input produces bounded, actionable failure | **PASSED** | `test_security`, `test_simulate` (malformed patch/config/policy) |

## 3. Security

| Gate | Result | Evidence |
|---|---|---|
| No unresolved critical/high defects | **PASSED within scope** | `DEFECT_REGISTER.md` has no open critical/high code defects; DEF-0008 is a usability/contract issue |
| Dependency audit completed or limitation recorded | **PASSED (trivially)** | zero runtime dependencies; no audit tool installed → limitation recorded |
| Repository code never executed | **PASSED** | `test_security.NoExecutionTests` |
| Path containment tests pass | **PASSED** | `test_security.PathContainmentTests` (incl. Windows drive-relative roots) |
| Secrets protected from output | **PASSED** | `test_security.SecretHygieneTests` |
| SBOM / provenance | **NOT_EXECUTED** | no tooling (B-02) |

## 4. Testing

| Gate | Result | Evidence |
|---|---|---|
| Full test suite passes | **PASSED** | 165 tests |
| ≥80% overall statement coverage | **PASSED** | 81.4% (5 231 / 6 424) via `benchmarks/coverage.py` |
| ≥90% coverage for critical domain logic | **FAILED** | impact 92.1%, policy 92.6%, semdiff 91.7%, model 90.3% **pass**; graph 86.1%, resolve 81.9%, store 82.6%, engine 73.1%, discovery 56.6% **miss** |
| Mutation score ≥80% on critical targets | **NOT_EXECUTED** | no mutation tool (B-02); manual mutation analysis is described in `DEFECT_REGISTER.md`, not scored |
| Fuzzing: no unresolved confirmed crash | **NOT_EXECUTED** | no fuzzer (B-02); adversarial fixtures cover the same boundaries by hand |
| Skipped tests documented | **PASSED** | one skip, reason recorded |

## 5. Performance

| Gate | Result | Evidence |
|---|---|---|
| Actual benchmark results recorded | **PASSED** | `docs/PERFORMANCE.md`, `benchmarks/bench.py` |
| Budgets evaluated | **PASSED** | all measured within the stated budgets except where noted |
| Large graph (100 k nodes) completed | **PASSED** | 15 configurations, worst 12.2 s build / 1.59 s traversal |
| 1 M nodes | **NOT_EXECUTED** | memory (documented in `PERFORMANCE.md`) |
| No unbounded traversal / uncontrolled memory | **PASSED** | every traversal bounded and tested (`test_graph_algorithms` truncation tests) |

## 6. Portability

| Gate | Result | Evidence |
|---|---|---|
| Windows verified | **PASSED** | this run |
| Linux verified | **NOT_EXECUTED** | no runner (B-06) |
| macOS verified | **NOT_EXECUTED** | no runner (B-06) |
| Platform-specific failures resolved | **PARTIAL** | one Windows-specific issue fixed (drive-relative roots); symlink test skips on Windows |

## 7. Product

| Gate | Result | Evidence |
|---|---|---|
| Installation smoke test | **PARTIAL** | `python -m butterfly version`, `--help`, `doctor`, `status`, `analyze` from the checkout: verified. Editable install / console script: **NOT_EXECUTED** (`setuptools` absent, B-09) |
| Quick start executes | **PASSED** | README commands run against the fixture |
| README commands match functionality | **PASSED** | every example was executed; unsupported items are in "Limitations"/"Roadmap" |
| JSON schema validated | **PARTIAL** | shape asserted in tests (`test_cli.test_json_document_shape`), no formal JSON Schema document yet |
| Exit codes tested | **PASSED** | `test_cli.PolicyExitCodes`, `DynamicScenarioExitCodes`, `AnalyzeContract` |
| Unsupported capabilities not advertised | **PASSED** | language support matrix and roadmap are explicit |

## 8. Research

| Gate | Result | Evidence |
|---|---|---|
| Novelty claims justified | **PASSED** | `NOVELTY_AND_DIFFERENTIATION.md` with falsification conditions |
| Evaluation datasets documented | **PASSED** | `docs/evaluation/DATASETS.md` |
| Precision/recall reproducible | **PARTIAL** | reproducible on fixtures; none exists for real repositories |
| Known false negatives disclosed | **PASSED** | `FALSE_NEGATIVE_REGISTER.md` (FN-01…FN-10) |

## 9. Verdict

| Category | Result |
|---|---|
| Blocking gates failed | 1 (critical-module coverage ≥90%) |
| Gates not executed | mutation, fuzz, SBOM, Linux/macOS, 1M-node, real-corpus accuracy |

**Release classification: verified alpha within documented scope.**
Not a release candidate: a release candidate requires the cross-platform matrix to
have run, a mutation/fuzz campaign, and at least one real-repository evaluation. See
`docs/BUTTERFLY_ENGINEERING_EXCELLENCE_REPORT.md` §Final classification.
