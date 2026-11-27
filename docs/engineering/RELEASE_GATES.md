# Release gates

Evaluated against the final Mission 4 source tree on 2026-11-27. Statuses:
`PASSED`, `FAILED`, `PARTIAL`, `NOT_EXECUTED`, `BLOCKED`. **A gate that could not be
executed is never marked PASSED.**

## 1. Correctness

| Gate | Result | Evidence |
|---|---|---|
| All mandatory supported fixtures & distributed polyglot lab pass | **PASSED** | `257` tests run, `256` passed, `0` failed, `1` skipped (`.\.venv\Scripts\python.exe -m coverage run --branch --source=butterfly -m unittest discover -s tests -t .`) |
| Graph reachability & SCC match independent oracles | **PASSED** | `test_graph_algorithms` BFS oracle (60 random graphs) & Tarjan SCC partition oracle (40 graphs) |
| Incremental analysis matches full rebuild | **PASSED** | `test_properties.IncrementalEditSequenceTests`, `test_store.Phase6CacheStressTests`, `test_typescript` TS `FactCache` (`DEF-0036`), `test_distributed_lab` |
| Multi-source fusion separates provenance & quarantines stale telemetry | **PASSED** | `test_evidence_fusion`: `STALE`/`REJECTED`/`UNVERIFIED` excluded, `MATCHED` corroborates without confidence inflation, gaps & conflicts surfaced |
| Cross-repo workspace federation & containment | **PASSED** | `test_workspace`, `test_distributed_lab` (Python SDK + FastAPI + EventBus + TS `fetch`; missing required repo forces `PARTIAL` -> exit `4` under `--strict`) |
| Architecture governance baseline diffing & cycle detection | **PASSED** | `test_architecture_evolution` (`new` vs `existing` vs `resolved` violations, `no_cycles`, `public_api_only`, `layer_order`, `critical_module_guard`) |

## 2. Reliability

| Gate | Result | Evidence |
|---|---|---|
| No unexplained failing tests | **PASSED** | `257` run / `256` passed / `1` documented Windows symlink privilege skip |
| No silent operational failure | **PASSED** | Typed `E_*` codes (`E_EVIDENCE*`, `E_CONFIG`, `E_USAGE`, Git/Cache); internal errors exit `3` |
| Corrupt cache recovery verified | **PASSED** | `test_store.CacheFailureTests`, `test_corrupt_row_json_and_sqlite_lock_error_do_not_crash` (includes row `adapter_version` mismatch check) |
| Invalid & hostile input bounded failure | **PASSED** | `test_security`, `test_evidence_fusion`, `benchmarks/fuzz.py --iterations 1000`: **5,000 executions in 1.133s, 0 failures** across 7 targets |

## 3. Security

| Gate | Result | Evidence |
|---|---|---|
| No unresolved critical/high defects | **PASSED** | `DEFECT_REGISTER.md` has zero open critical/high defects (`DEF-0001..0036` resolved/dispositioned) |
| Dependency audit completed | **PASSED** | Core Python product has **0** third-party runtime dependencies (`pyproject.toml`); isolated optional TS/JS backend uses `typescript@5.9.3` (Apache-2.0); `coverage@7.17.5` (Apache-2.0) is `.venv` dev-only |
| Repository code never executed (Python or TS/JS) | **PASSED** | `test_security.HostileFileTests.test_repository_code_is_never_executed`; `_ts_extractor.cjs` uses synthetic non-executing `ts.CompilerHost` |
| Path containment, secret redaction & terminal hygiene | **PASSED** | `test_security`, `test_evidence_fusion` (16 MiB / 50k records / 32-depth JSON bounds, `..` rejected, credential keys redacted `[REDACTED]`), `test_workspace` containment |
| GitHub Actions SHA pinning | **PASSED** | `.github/workflows/ci.yml` and `butterfly-pr.yml` all `uses:` pinned to verified 40-char commit SHAs |
| SBOM / provenance | **PASSED** | CycloneDX 1.5 JSON (`v3`) updated at `docs/sbom.cdx.json` |

## 4. Testing & Empirical Assurance

| Gate | Result | Evidence |
|---|---|---|
| Full test suite passes | **PASSED** | `257` run (`256` passed, `1` skipped) |
| >=80% overall statement+branch coverage | **PASSED** | **83%** statement+branch across `8,959` statements + `3,840` branches (`coverage --branch`); `services` `98%`, `config` `97%`, `adapters` `96%`, `gitutil` `95%`, `testimpact` `92%`, `report` `92%`, `semdiff` `92%`, `util` `92%`, `graph` `90%` (`__init__` `100%`) |
| Newly added & lower-branch modules coverage | **PARTIAL** | `fusion` `67%`, `cli` `72%`, `architecture` `76%`, `evidence` `76%`, `workspace` `76%`, `resolve` `83%` |
| Mutation score >=80% on critical targets | **PASSED** | `benchmarks/mutate.py`: **64/64 (100.0%) KILLED**, `0` survived, `0` timeout, `0` errors |
| Fuzzing: no unresolved confirmed crash | **PASSED** | `benchmarks/fuzz.py --iterations 1000`: **5,000 executions in 1.133s, 0 failures** (`atheris` absent) |
| External Python + TS/JS corpus evaluation | **PASSED locally** | `eval_external.py` (`320` sites held-out F1 `0.9937`, `52` commits `semAcc=0.9808`); `eval_ts_external.py` (`367` TS/JS sites held-out F1 `0.8664`, `0/67` over-claims; `51` commits held-out `semAcc=1.0000`, overall `0.9804`) |

## 5. Performance

| Gate | Result | Evidence |
|---|---|---|
| Actual benchmark results recorded | **PASSED** | `benchmarks/bench.py` (`0.628s` cold / `0.470s` warm on `butterfly-commerce-lab`; `6.869s` / `230.2 MB` peak on 100k dense) |
| 1M-node scale & memory compaction verified | **PASSED** | Slotted `Node`/`Edge` + compact `_out`/`_in` tuples (`model.py`): **1M-node chain `763.5 MB` peak**, `24.092s` build, `0.00050s` reverse BFS |

## 6. Portability & Product

| Gate | Result | Evidence |
|---|---|---|
| Windows verified | **PASSED** | Full 257-test suite + packaging wheel install + outside-checkout `backend doctor typescript` & TS analysis (`tests/test_packaging.py`) |
| Linux verified | **NOT_EXECUTED** | No Linux CI/Docker/WSL runner available (`B-06`) |
| macOS verified | **NOT_EXECUTED** | No macOS CI runner executed (`B-06`) |

## 7. Verdict

**Release classification: verified distributed multi-repo polyglot beta on Windows within evaluated Python + TypeScript/JavaScript, workspace federation, runtime evidence fusion, and architectural governance scope (not multi-OS GA).** Promoting to release candidate / multi-OS GA requires executing `.github/workflows/ci.yml` on hosted Linux and macOS runners (`B-06`) and raising branch coverage on `cli.py`, `fusion.py`, `evidence.py`, `architecture.py`, and `workspace.py`.
