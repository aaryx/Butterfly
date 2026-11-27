# Release gates

Evaluated against the final Mission 3 source tree on 2026-11-27. Statuses:
`PASSED`, `FAILED`, `PARTIAL`, `NOT_EXECUTED`, `BLOCKED`. **A gate that could not be
executed is never marked PASSED.**

## 1. Correctness

| Gate | Result | Evidence |
|---|---|---|
| All mandatory supported fixtures & polyglot lab pass | **PASSED** | `237` tests run, `236` passed, `0` failed, `1` skipped (`.\.venv\Scripts\python.exe -m unittest discover -s tests -t .`) |
| Graph reachability matches an independent implementation | **PASSED** | `test_graph_algorithms` BFS shortest-distance oracle (60 random graphs) & Tarjan SCC partition oracle (40 graphs) |
| Incremental analysis matches full rebuild | **PASSED** | `test_properties.IncrementalEditSequenceTests`, `test_store.Phase6CacheStressTests` |
| Semantic changes & behavioral signals mapped for supported cases | **PASSED** | `test_semdiff`, `test_behavioral_and_contracts`, `test_cross_language`, `test_polyglot_lab` |
| No unresolved dependency silently treated as safe | **PASSED** | `test_scenarios.ScenarioFiveDynamic`, `test_uncertainty_scope`, `test_polyglot_lab` (`PARTIAL` never passes `--strict`; `compare` warns when fewer affected entities mask higher uncertainty) |
| Every consequential finding has evidence or an explicit unknown | **PASSED** | `test_properties.ReportInvariantTests`, `test_compare_slice` |

## 2. Reliability

| Gate | Result | Evidence |
|---|---|---|
| No unexplained failing tests | **PASSED** | `237` run / `236` passed / `1` documented Windows symlink privilege skip |
| No silent operational failure | **PASSED** | every error path returns typed `E_*`; internal errors exit `3` |
| Corrupt cache recovery verified | **PASSED** | `test_store.CacheFailureTests`, `test_corrupt_row_json_and_sqlite_lock_error_do_not_crash` |
| Interrupted writes do not publish inconsistent state | **PASSED within scope** | SQLite single-commit batch + WAL + atomic JSON replace + corrupt-row auto-reextraction |
| Invalid & hostile input produces bounded failure | **PASSED** | `test_security`, `test_behavioral_and_contracts`, `benchmarks/fuzz.py --iterations 1000`: **4,500 executions in 1.142s, 0 failures** |

## 3. Security

| Gate | Result | Evidence |
|---|---|---|
| No unresolved critical/high defects | **PASSED** | `DEFECT_REGISTER.md` has zero open critical/high defects (`DEF-0001..0033` resolved; only `DEF-0007`, `DEF-0017`, `DEF-0018` remain open non-critical items) |
| Dependency audit completed | **PASSED** | Core Python product has **0** third-party runtime dependencies (`pyproject.toml`); isolated optional JS/TS backend uses `typescript@5.9.3` (Apache-2.0) under `.butterfly-backends/ts/`; `codeql`/`semgrep`/`pip-audit` `NOT_INSTALLED` |
| Repository code never executed (Python or TS/JS) | **PASSED** | `test_security.HostileFileTests.test_repository_code_is_never_executed`; `_ts_extractor.cjs` uses synthetic non-executing `ts.CompilerHost` |
| Path containment tests pass | **PASSED** | `test_security.PathContainmentTests` + anchored `.gitignore` + `GIT_DIR`/`GIT_EXTERNAL_DIFF` isolation + `is_within` in `slice --include-source` |
| Secrets & terminal controls protected from output | **PASSED** | `test_security.SecretHygieneTests` + `test_compare_slice` `redact_secrets()` verification |
| SBOM / provenance | **PASSED** | CycloneDX 1.5 JSON updated at `docs/sbom.cdx.json` |

## 4. Testing

| Gate | Result | Evidence |
|---|---|---|
| Full test suite passes | **PASSED** | `237` run (`236` passed, `1` skipped) |
| >=80% overall statement coverage | **PASSED** | **84.8%** (`8,690 / 10,250`) via `benchmarks/coverage.py` |
| >=90% coverage for critical domain logic | **PARTIAL** | `report` 95.4%, `policy` 93.3%, `semdiff` 92.8%, `testimpact` 91.9%, `adapters` 90.0%, `engine` 89.9% pass/near-bar; `graph` 87.0%, `impact` 86.5%, `pyextract` 86.4%, `behavior` 86.0%, `contracts` 84.8%, `uncertainty` 84.4%, `resolve` 83.2%, `tsadapter` 78.5%, `discovery` 77.7%, `services` 77.7%, `gitutil` 75.8% |
| Mutation score >=80% on critical targets | **PASSED** | `benchmarks/mutate.py`: **32/32 (100.0%) KILLED**, `0` survived, `0` timeout, `0` errors |
| Fuzzing: no unresolved confirmed crash | **PASSED** | `benchmarks/fuzz.py --iterations 1000`: **4,500 executions in 1.142s, 0 failures** (`atheris` absent) |
| Skipped tests documented | **PASSED** | 1 skip (`test_symlink_escape_is_reported_not_followed`, Windows privilege) |

## 5. Performance

| Gate | Result | Evidence |
|---|---|---|
| Actual benchmark results recorded | **PASSED** | `benchmarks/bench.py`, `benchmarks/scale_1m.py` |
| Memory optimization & budgets verified | **PASSED** | Slotted `Location`/`Node`/`Edge` + lazy `_meta`: **1M-node chain peak dropped from 1,384.8 MB to 929.2 MB (-32.9%)**, `24.705s` build, `0.00120s` reverse BFS |
| Large graph (100k nodes) completed | **PASSED** | `100k` dense (599,996 edges) `8.091s` build, `1.2909s` reverse BFS, `230.2 MB` peak; plus 6 additional 50k graph topologies measured (`sparse`, `fanin`, `dag`, `diamond`, `bipartite`, `cycle`) |
| No unbounded traversal / uncontrolled memory | **PASSED** | `test_graph_algorithms` truncation tests + bounded vs unbounded metrics in `scale_1m.py` |

## 6. Portability

| Gate | Result | Evidence |
|---|---|---|
| Windows verified | **PASSED** | Full 237-test suite + spaces/Unicode/CRLF/`NO_COLOR`/clean-venv packaging verified |
| Linux verified | **NOT_EXECUTED** | No CI runner executed (`B-06`) |
| macOS verified | **NOT_EXECUTED** | No CI runner executed (`B-06`) |
| Platform-specific failures resolved | **PARTIAL** | Drive-relative roots, CRLF parity, Unicode/spaces paths passing on Windows; symlink test skips without Windows privilege |

## 7. Product

| Gate | Result | Evidence |
|---|---|---|
| Packaging build & clean-venv install | **PASSED locally (B-09 resolved)** | `tests/test_packaging.py` + `twine check dist/*` + clean-venv wheel install, upgrade/uninstall & outside-checkout CLI smoke tests |
| Developer CLI & cross-language workflows | **PASSED** | `analyze`, `diff`, `impact`, `explain`, `slice`, `compare`, `simulate`, `tests`, `policy`, `check`, `coverage`, `doctor`, `cache` verified |
| Exit codes tested | **PASSED** | `0/1/2/3/4` verified including `--strict` on polyglot `PARTIAL` fixture (`exit 4`) |
| Unsupported capabilities not advertised | **PASSED** | Dynamic URLs/imports/SQL, YAML OpenAPI, non-Python/TS/JS files, and Linux/macOS CI non-execution explicitly disclosed |

## 8. Empirical Evaluation & Research

| Gate | Result | Evidence |
|---|---|---|
| External open-source repository corpus | **PASSED locally (B-07 resolved)** | `benchmarks/eval_external.py` (`320` call sites across `requests`, `httpx`, `flask`: overall P=`0.9701` R=`0.9848` F1=`0.9774`, held-out P=`1.0000` R=`0.9875` F1=`0.9937`; `52` historical commits: overall `semAcc=0.9808`, `noop=5/6`, `symR=0.9902`, `guardFP=0`) |
| Synthetic change-impact scenarios | **PASSED** | `benchmarks/eval_corpus.py`: `32` Git scenarios overall P=`1.0000` R=`0.9667` F1=`0.9831` (`noop=4/4`, `scope=4/4`; legacy self-host line-pinned call-site labels apply to Mission 2 commit pre-Mission 3 expansion) |
| Cross-language flagship fixture | **PASSED** | `fixtures/butterfly-polyglot-commerce-lab` + `tests/test_polyglot_lab.py` (Python + TypeScript + OpenAPI + SQL + EventBus across 3 scoped services) |

## 9. Verdict

**Release classification: verified polyglot beta on Windows within evaluated Python + TypeScript/JavaScript scope (not a release candidate).**
Linux and macOS GitHub Actions matrix runs remain `NOT_EXECUTED` (`B-06`), and critical-module >=90% coverage remains `PARTIAL`; promoting to release candidate / multi-OS GA requires running `.github/workflows/ci.yml` on Linux and macOS runners and driving `gitutil.py` / `discovery.py` / `resolve.py` above 90% coverage.
