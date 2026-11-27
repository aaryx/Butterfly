# Release gates

Evaluated against the Mission 5 (Project Phoenix) source tree on 2026-11-28. Statuses:
`PASSED`, `FAILED`, `PARTIAL`, `NOT_EXECUTED`, `BLOCKED`. **A gate that could not be
executed is never marked PASSED.**

## 1. Correctness

| Gate | Result | Evidence |
|---|---|---|
| All mandatory supported fixtures, 12 journeys & distributed lab pass | **PASSED** | `275` tests run, `274` passed, `0` failed, `1` documented Windows symlink skip (`.\.venv\Scripts\python.exe -m coverage run --branch --source=butterfly -m unittest discover -s tests -t .`) |
| Graph reachability & SCC match independent oracles | **PASSED** | `test_graph_algorithms` BFS oracle (60 random graphs) & Tarjan SCC partition oracle (40 graphs) |
| Incremental analysis matches full rebuild | **PASSED** | `test_properties.IncrementalEditSequenceTests`, `test_store.Phase6CacheStressTests`, `test_typescript` TS `FactCache` (`DEF-0036`), `test_packaging.test_upgrade_compatibility_from_legacy_config_and_old_adapter_cache`, `test_distributed_lab` |
| Multi-source fusion separates provenance & quarantines stale telemetry | **PASSED** | `test_evidence_fusion`: `STALE`/`REJECTED`/`UNVERIFIED` excluded, `MATCHED` corroborates without confidence inflation, gaps & conflicts surfaced |
| Cross-repo workspace federation & containment | **PASSED** | `test_workspace`, `test_distributed_lab` (realpath containment, `ambiguous_package_owner` blocking, missing required repo forces `PARTIAL` -> exit `4` under `--strict`) |
| Architecture governance baseline diffing & cycle detection | **PASSED** | `test_architecture_evolution` (`new` vs `existing` vs `resolved` violations, `no_cycles`, `public_api_only`, `layer_order`, `critical_module_guard`) |

## 2. Reliability

| Gate | Result | Evidence |
|---|---|---|
| No unexplained failing tests | **PASSED** | `275` run / `274` passed / `1` documented Windows symlink privilege skip |
| No silent operational failure | **PASSED** | Typed `E_*` codes (`E_EVIDENCE*`, `E_CONFIG`, `E_USAGE`, Git/Cache); `tests/test_ci_simulations.py` verifies `E_GIT` exit `3` on shallow `depth=1` clones |
| Corrupt cache recovery & retention verified | **PASSED** | `test_store.CacheFailureTests`, `test_performance_retention.py` (`8` repeated workspace/evidence cycles `< 8 MB` growth, `< 64 MB` peak) |
| Invalid & hostile input bounded failure | **PASSED** | `test_security` (20 tests incl. UNC/drive-rel/tsconfig-plugins/URL-redaction), sustained `benchmarks/fuzz.py --minutes 2.0 --iterations 600`: **78,750 executions in 120.011s, peak 3.82 MB, 0 failures** |

## 3. Security

| Gate | Result | Evidence |
|---|---|---|
| No unresolved critical/high defects | **PASSED** | `DEFECT_REGISTER.md` has zero open critical/high defects (`DEF-0001..0036` resolved/dispositioned) |
| Dependency audit completed | **PASSED** | Core Python product has **0** third-party runtime dependencies (`pyproject.toml`); isolated optional TS/JS backend uses `typescript@5.9.3` (Apache-2.0); `coverage@7.17.5` dev-only |
| Repository code never executed (Python or TS/JS) | **PASSED** | `test_security.HostileFileTests` + `test_typescript` + malicious `tsconfig.json` `compilerOptions.plugins` test (`0` execution) |
| Path containment, secret redaction & terminal hygiene | **PASSED** | `test_security`, `test_evidence_fusion`, consolidated `util.redact_secrets` (redacts query `token=` and `Bearer ` tokens across slices and OTel attributes) |
| GitHub Actions SHA pinning | **PASSED** | `.github/workflows/ci.yml` and `butterfly-pr.yml` all `uses:` pinned to verified 40-char commit SHAs |
| SBOM / provenance & community health | **PASSED** | CycloneDX 1.5 JSON (`v4`) at `docs/sbom.cdx.json`; `CODE_OF_CONDUCT.md` + GitHub issue/PR templates |

## 4. Testing & Empirical Assurance

| Gate | Result | Evidence |
|---|---|---|
| Full test suite passes | **PASSED** | `275` run (`274` passed, `1` skipped) |
| >=90% Statement AND >=85% Branch coverage (measured separately) | **PASSED** | **Statement: `8,420/9,040 = 93.14%`**, **Branch: `3,308/3,884 = 85.17%`** (combined `89%+`, zero excluded modules) |
| Mutation score >=80% on critical targets | **PASSED** | `benchmarks/mutate.py`: **106/106 (100.0%) KILLED**, `0` survived, `0` timeout, `0` errors |
| Sustained fuzzing: no unresolved confirmed crash | **PASSED** | `benchmarks/fuzz.py --minutes 2.0 --iterations 600`: **78,750 executions in 120.011s, 0 failures** |
| External Python + TS/JS + Fresh unseen evaluation | **PASSED** | `eval_external.py` (`320` Py sites held-out F1 `0.9937`); `eval_ts_external.py` (`367` TS sites held-out F1 **`0.9600`**, overall `0.9632`, `0/67` unkFP); `eval_fresh.py` (`555` unseen sites across 7 repos `P=0.9661, R=0.9415, F1=0.9536`, **`0/89` unkFP**; `116` commits `semAcc=0.8534`, `evPath=1.0000`) |
| Test-selection safety & reduction evaluation | **PASSED** | `benchmarks/eval_test_selection.py`: `all_safe=true`, `mean_recall=1.0`, `mean_precision=1.0`, localized 60% reduction + full-suite safety fallback |

## 5. Performance & Packaging

| Gate | Result | Evidence |
|---|---|---|
| 1M-node scale & multi-shape benchmarks | **PASSED** | `benchmarks/scale_1m.py`: **1M chain `763.5 MB` peak**, `28.235s` build, `0.00029s` BFS, `5.455s` SCC + 50k sparse/fanin/dag/diamond/bipartite/cycle |
| Build artifacts (`sdist` + `wheel`) & upgrade compatibility | **PASSED** | `python -m build --no-isolation` + `twine check dist/*` PASSED; `test_packaging.py` verifies clean-venv install & legacy v0.1/v0.3 cache upgrade |

## 6. Portability & Product

| Gate | Result | Evidence |
|---|---|---|
| Windows verified | **PASSED** | Full 275-test suite + packaging wheel install + sustained fuzzing + 106/106 mutation + external corpora |
| Linux verified | **NOT_EXECUTED** | `.github/workflows/ci.yml` ready; awaits user approval to push `main` to `https://github.com/aaryx/Butterfly.git` (`B-06`) |
| macOS verified | **NOT_EXECUTED** | `.github/workflows/ci.yml` ready; awaits user approval to push `main` to `https://github.com/aaryx/Butterfly.git` (`B-06`) |

## 7. Verdict

**Release classification: locally hardened, independently evaluated distributed polyglot beta / pre-RC on Windows; multi-OS GA / RC verification pending real GitHub Actions execution (`B-06`) upon user push approval.**
