# Release gates

Evaluated against the final source tree on 2026-11-27. Statuses: `PASSED`,
`FAILED`, `PARTIAL`, `NOT_EXECUTED`, `BLOCKED`. **A gate that could not be executed
is never marked PASSED.**

## 1. Correctness

| Gate | Result | Evidence |
|---|---|---|
| All mandatory supported fixtures pass | **PASSED** | 208 tests run, 207 passed, 0 failed, 1 skipped (`python -m unittest discover -s tests -t .`) |
| Graph reachability matches an independent implementation | **PASSED** | `test_graph_algorithms` BFS shortest-distance oracle (60 graphs) & Tarjan SCC partition oracle (40 graphs) |
| Incremental analysis matches full rebuild | **PASSED** | `test_properties.IncrementalEditSequenceTests`, `test_store.Phase6CacheStressTests` (incl. Phase 2 fields) |
| Semantic changes mapped for supported cases | **PASSED** | `test_semdiff` (relocations, decorators, aliases, docstrings, duplicates) |
| No unresolved dependency silently treated as safe | **PASSED** | `test_scenarios.ScenarioFiveDynamic`, `test_uncertainty_scope` (`PARTIAL` never passes `--strict` in active scope) |
| Every consequential finding has evidence or an explicit unknown | **PASSED** | `test_properties.ReportInvariantTests` |

## 2. Reliability

| Gate | Result | Evidence |
|---|---|---|
| No unexplained failing tests | **PASSED** | 208 run / 207 passed / 1 documented Windows symlink privilege skip |
| No silent operational failure | **PASSED** | every error path returns typed `E_*`; internal errors exit 3 |
| Corrupt cache recovery verified | **PASSED** | `test_store.CacheFailureTests`, `test_corrupt_row_json_and_sqlite_lock_error_do_not_crash` |
| Interrupted writes do not publish inconsistent state | **PASSED within scope** | SQLite single-commit batch + WAL + atomic JSON replace + corrupt-row auto-reextraction |
| Invalid input produces bounded, actionable failure | **PASSED** | `test_security`, `test_simulate`, 4,000-run fuzz campaign (`0 failures`) |

## 3. Security

| Gate | Result | Evidence |
|---|---|---|
| No unresolved critical/high defects | **PASSED** | `DEFECT_REGISTER.md` has zero open critical/high defects (`DEF-0008`, `DEF-0022..0026` fixed) |
| Dependency audit completed or limitation recorded | **PASSED (within stdlib)** | 0 third-party runtime deps; `codeql`/`semgrep`/`pip-audit` `NOT_INSTALLED` |
| Repository code never executed | **PASSED** | `test_security.HostileFileTests.test_repository_code_is_never_executed` |
| Path containment tests pass | **PASSED** | `test_security.PathContainmentTests` + anchored `.gitignore` + `GIT_DIR`/`GIT_EXTERNAL_DIFF` isolation |
| Secrets & terminal controls protected from output | **PASSED** | `test_security.SecretHygieneTests` + `test_terminal_bidi_ansi_and_newline_sanitized_across_reports` |
| SBOM / provenance | **PASSED** | CycloneDX 1.5 JSON generated at `docs/sbom.cdx.json` |

## 4. Testing

| Gate | Result | Evidence |
|---|---|---|
| Full test suite passes | **PASSED** | 208 run (`207` passed, `1` skipped) |
| ≥80% overall statement coverage | **PASSED** | 84.3% (`6,412 / 7,604`) via `benchmarks/coverage.py` |
| ≥90% coverage for critical domain logic | **PARTIAL / FAILED** | `report` 95.3%, `policy` 93.3%, `impact` 93.1%, `semdiff` 92.0%, `testimpact` 91.9%, `engine` 91.1%, `model` 90.3% **pass**; `graph` 87.0%, `pyextract` 84.9%, `contracts` 84.8%, `store` 84.3%, `resolve` 82.1%, `cli` 78.1%, `discovery` 77.3%, `gitutil` 75.8% remain **below 90%** |
| Mutation score ≥80% on critical targets | **PASSED** | `benchmarks/mutate.py`: **19/20 (95.0%) KILLED**, 1 defensive-invariant survivor (`M03`), 0 errors |
| Fuzzing: no unresolved confirmed crash | **PASSED** | `benchmarks/fuzz.py --iterations 1000`: **4,000 executions in 0.99 s, 0 failures** (`atheris` absent) |
| Skipped tests documented | **PASSED** | 1 skip (`test_symlink_escape_is_reported_not_followed`, Windows privilege) |

## 5. Performance

| Gate | Result | Evidence |
|---|---|---|
| Actual benchmark results recorded | **PASSED** | `docs/PERFORMANCE.md`, `benchmarks/bench.py`, `benchmarks/scale_1m.py` |
| Budgets evaluated | **PASSED** | 100k dense build `9.40 s`, reverse BFS `1.05 s`, warm fixture `0.448 s`, 68-file self-host build `4.375 s` |
| Large graph (100 k nodes) completed | **PASSED** | 15 configurations measured |
| 1 M nodes | **PASSED (chain)** | `benchmarks/scale_1m.py`: 1,000,000 nodes / 999,999 edges measured (`26.94 s` build, `1,384.8 MB` peak, `1.31 ms` reverse BFS); dense 6M-edge variant omitted for host RAM margin |
| No unbounded traversal / uncontrolled memory | **PASSED** | `test_graph_algorithms` truncation tests |

## 6. Portability

| Gate | Result | Evidence |
|---|---|---|
| Windows verified | **PASSED** | Full suite + spaces/Unicode/CRLF/`NO_COLOR`/outside-checkout verified |
| Linux verified | **NOT_EXECUTED** | No CI runner executed (B-06) |
| macOS verified | **NOT_EXECUTED** | No CI runner executed (B-06) |
| Platform-specific failures resolved | **PARTIAL** | Drive-relative roots, CRLF parity, Unicode/spaces paths passing on Windows; symlink test skips without Windows privilege |

## 7. Product

| Gate | Result | Evidence |
|---|---|---|
| Installation smoke test | **BLOCKED (editable/wheel)** | Outside-checkout & Unicode CLI execution verified via `PYTHONPATH`; `pip install -e .` **BLOCKED (B-09)** because `setuptools` is absent offline |
| Quick start / CLI E2E journeys execute | **PASSED** | All 15 developer CLI journeys (`version`, `doctor`, `init`, `index`, `analyze`, `report`, `explain`, `coverage`, `tests`, `check`, `simulate --remove`, `cache`) exit as documented |
| Exit codes tested | **PASSED** | `0/1/2/3/4` verified including `--scope change --strict` |
| Unsupported capabilities not advertised | **PASSED** | Language support matrix, `--scope change` non-safety note, and blockers explicit |

## 8. Research

| Gate | Result | Evidence |
|---|---|---|
| Novelty claims justified | **PASSED** | `NOVELTY_AND_DIFFERENTIATION.md` |
| Evaluation datasets documented | **PASSED** | `docs/evaluation/corpus_manifest.json`, `call_site_labels.json`, `DATASETS.md` |
| Precision/recall reproducible | **PASSED (local + self-host)** | `benchmarks/eval_corpus.py`: 247 call sites `P=0.9931 / R=0.9796 / F1=0.9863`; 32 scenarios `P=1.0000 / R=0.9000 / F1=0.9474` (external GitHub clones `BLOCKED`, B-07) |
| Known false negatives disclosed | **PASSED** | `FALSE_NEGATIVE_REGISTER.md` (FN-01…FN-14, incl. 3 held-out scenario misses) |

## 9. Verdict

| Category | Result |
|---|---|
| Blocking gates failed | 1 partial (`discovery` 77.3%, `gitutil` 75.8%, `resolve` 82.1% below 90%; 7 critical modules ≥90%) |
| Gates not executed / blocked | Linux/macOS CI (`NOT_EXECUTED`, B-06), external GitHub clones (`BLOCKED`, B-07), editable install (`BLOCKED`, B-09) |
| Newly passed in Mission 2 | Mutation 19/20 (95.0%), Fuzz 4,000 runs (0 failures), SBOM (`docs/sbom.cdx.json`), 1M-node chain scaling, 247-site + 32-scenario eval |

**Release classification: verified beta candidate on Windows within local-corpus scope.**
Not a public general-availability release: promoting to full GA/RC requires running CI on Linux/macOS (B-06), unblocking offline packaging (`setuptools`, B-09), and evaluating against cloned external open-source repositories (B-07). See `docs/BUTTERFLY_ENGINEERING_EXCELLENCE_REPORT.md` §Final classification.
