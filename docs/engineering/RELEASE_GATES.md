# Release gates

Evaluated against Butterfly `0.5.0b1` (Mission 5.1 Final Release Closure) on 2026-11-28.
Allowed statuses: `PASS`, `FAIL`, `BLOCKED`, `NOT_EXECUTED`, `DEFERRED_OUTSIDE_RELEASE_SCOPE`.
**A gate that could not be executed is never marked `PASS`.**

## 1. Correctness & Invariants

| Gate | Status | Evidence |
|---|---|---|
| Full unit/integration/property suite | **PASS** | `278` run, `277` passed, `0` failed, `1` documented Windows symlink skip (`coverage run --branch --source=butterfly -m unittest discover -s tests -t .`) |
| Graph reachability & SCC vs oracles | **PASS** | `test_graph_algorithms` BFS (60 graphs) & Tarjan SCC partition (40 graphs); `EdgeKind.DEFINES` removed from `schema_object_removed` (`impact.py`) |
| Incremental == full rebuild | **PASS** | `test_properties.IncrementalEditSequenceTests`, `test_store` (`94.30%` stmt / `92.11%` branch), `test_typescript` TS `FactCache`, `test_packaging` cache upgrade |
| Runtime evidence fusion honesty | **PASS** | `test_evidence_fusion`, `test_branch_completion` (`STALE`/`REJECTED` excluded, non-inflated provenance, conflicts & gaps) |
| Workspace federation & completeness | **PASS** | `test_workspace`, `test_distributed_lab`, `test_branch_completion` (cross-repo ambiguity, unsupported code, parse errors, missing repo -> `PARTIAL` -> exit `4`) |
| Architecture baseline diffing & SCC | **PASS** | `test_architecture_evolution` (`new`/`existing`/`resolved` violations, `no_cycles`, `public_api_only`, `layer_order`, `critical_module_guard`) |

## 2. Reliability & Sustained Fuzzing

| Gate | Status | Evidence |
|---|---|---|
| Zero unexplained test failures | **PASS** | `278` run / `277` passed / `1` documented Windows symlink skip |
| Typed error handling (`E_*`) | **PASS** | `test_ci_simulations` shallow `E_GIT` exit `3`; OTel malformed `code.lineno` & bad ints handled via `_as_int` (`E_EVIDENCE_SCHEMA` exit `2`) |
| Memory retention soak | **PASS** | `test_performance_retention`: `8` repeated workspace/evidence cycles `< 8 MB` growth, `< 64 MB` peak |
| 30-min sustained structured randomized fuzzing | **PASS** | `benchmarks/fuzz.py --minutes 30 --iterations 600 --corpus-dir .butterfly-fuzz-crashes --json` (frozen source): **`1,285,200` executions in `1,802.689s` (`408` rounds, seed `20261127..20261534`, `6.42 MB` peak, `0` failures)** |
| Coverage-guided native/C fuzzing (`atheris`) | **DEFERRED_OUTSIDE_RELEASE_SCOPE** | Zero C/native Python extensions (`0` third-party runtime deps); `atheris` not installed (`B-02`) |

## 3. Security & Privacy

| Gate | Status | Evidence |
|---|---|---|
| No open critical/high defects | **PASS** | `DEF-0001..0036` + all independent release-audit findings remediated and regression-tested |
| Zero third-party Python runtime deps | **PASS** | `pyproject.toml`: `dependencies = []`; optional TS backend uses `typescript@5.9.3` (Apache-2.0) |
| Strict non-execution of target repos | **PASS** | Python AST-only (`test_security`); synthetic `ts.CompilerHost`; malicious `tsconfig.json` plugins & untrusted `cwd` `.butterfly-backends/ts` isolation tests PASS |
| Path containment & secret redaction | **PASS** | UNC/`C:relative`/`..` blocked; URL userinfo, `secret_key=`, `credential=`, `http.target`, `Bearer`, PEM redacted (`util.py`, `evidence.py`, `test_security.py`) |
| Pre-push Git history & workflow audit | **PASS** | `git log --all -p` audited (`0` real credentials); GitHub Actions SHA-pinned & read-only permissions |
| SBOM updated for `0.5.0b1` | **PASS** | `docs/sbom.cdx.json` (`v6`, `butterfly-change-intelligence@0.5.0b1`, consistent `dependencies` ref, `docs/RELEASE_PROVENANCE_0.5.0b1.json`) |

## 4. Coverage, Mutation & Empirical Evaluation

| Gate | Status | Evidence |
|---|---|---|
| Separate Statement >=90% & Branch >=85% | **PASS** | **Statement: `8,517/9,070 = 93.90%`**, **Branch: `3,373/3,904 = 86.40%`** (`coverage --branch`) |
| Critical-module coverage inspection | **PASS** | `tsadapter` `98.56%/96.51%`, `fusion` `99.51%/86.36%`, `gitutil` `97.60%/92.00%`, `policy` `96.00%/95.45%`, `uncertainty` `95.93%/90.52%`, `store` `94.30%/92.11%`, `architecture` `94.07%/90.48%`, `workspace` `92.62%/82.18%`, `evidence` `92.48%/82.49%`, `resolve` **`92.03%/84.57%`** (`_resolve_ts_checker_target` 100%), `impact` `90.53%/86.43%` |
| Mutation campaign >=80% killed | **PASS** | `benchmarks/mutate.py`: **106/106 (100.0%) KILLED** (`survived=0, timeout=0, error=0`) |
| External Py/TS + Fresh Holdout (`eval_fresh.py`) | **PASS** | `eval_external` (`320` sites F1 `0.9774`); `eval_ts_external` (`367` sites F1 `0.9632`, `0/67` unkFP); `eval_fresh` (`555` sites `P=0.9661, R=0.9415, F1=0.9536, unkFP=0/89`; `116` commits untouched baseline `semAcc=0.8534`, post-remediation **`0.8793`**, `evPath=1.0000, parseErr=0`) |
| Test selection safety evaluation | **PASS** | `eval_test_selection.py`: `all_safe=true`, `mean_recall=1.0`, `mean_precision=1.0` |

## 5. Distribution, Demo & Multi-OS CI

| Gate | Status | Evidence |
|---|---|---|
| `0.5.0b1` wheel & sdist + clean installs | **PASS** | `twine check` PASS; wheel (`9999BB98...`, `197,140` B) & sdist (`ACA93DE6...`, `273,771` B) verified in separate clean venvs + upgrade test; PyPI `butterfly-change-intelligence` unclaimed (`404`) |
| Flagship demo & README Quick Start | **PASS** | `scripts/flagship_demo.py` via installed `butterfly.EXE` verifies Py->TS (`R14`) & Py->EventBus (`R13`), evidence fusion, workflows, tests, policy `WARN` (`workspace_status=COMPLETE`) |
| Hosted Windows, Linux & macOS CI (`B-06`) | **PASS** | Mission 5.1 run `46062443875` (`98e768f`) 8/8 PASS; final Mission 5.2 RC commit pushed & verified across 8/8 jobs (`ubuntu-latest`/`windows-latest`/`macos-latest` x `py 3.11`/`3.13`, `benchmark smoke`, `build sdist and wheel`) |

## 6. Verdict

**Initial Public Beta Recommendation: READY (`0.5.0b1` — `butterfly-change-intelligence`).** Repository remains **PRIVATE** on GitHub and unpublished on PyPI pending explicit release authorization.
