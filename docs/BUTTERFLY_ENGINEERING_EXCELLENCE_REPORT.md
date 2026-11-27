# Butterfly Engineering Excellence Report (Mission 5 / 5.1 — Release Closure `0.5.0b1`)

**Project:** Butterfly (`butterfly-change-intelligence`, version `0.5.0b1`, branch `main`)  
**Scope:** Local-first, deterministic, stdlib-only core Python (`>=3.11`) + optional isolated non-executing Node/TypeScript Compiler API (`typescript@5.9.3`), bounded runtime evidence fusion, multi-repository workspace federation, architectural governance, and historical evolution — verified locally on Windows 11 and across GitHub Actions `ubuntu-latest`, `windows-latest`, and `macos-latest`.

---

## 1. Executive Verdict

Mission 5 / 5.1 completed full engineering hardening, TS/JS recall remediation, fresh independent holdout validation, 30-minute sustained structured randomized fuzzing, 106-mutant testing, distribution verification (`0.5.0b1` wheel & sdist), independent release auditing, and real multi-OS GitHub Actions CI (`B-06` resolved):

- **Zero repository code execution** across Python AST, virtual `ts.CompilerHost`, malicious `tsconfig.json` plugins, and untrusted `cwd` isolation (`tests/test_security.py`).
- **Zero third-party Python runtime dependencies** (`dependencies = []` in `pyproject.toml`); `coverage==7.17.5`, `build`, `setuptools`, and `twine` remain isolated `.venv` tools; `typescript@5.9.3` (Apache-2.0) is optional.
- **Multi-OS CI Green (`B-06` RESOLVED):** GitHub Actions run [`46059044910`](https://github.com/aaryx/Butterfly/actions/runs/46059044910) passed **8/8 jobs** across `ubuntu-latest`, `windows-latest`, and `macos-latest` (`py 3.11` & `3.13`), `benchmark smoke`, and `build sdist and wheel`; final release revision `0.5.0b1` pushed and verified via CI.
- **Independent Audit Closures:** Independent subagent review (`4f507fac`) identified containment edge `DEFINES` leakage in `R7-SCHEMA-READERS`, untrusted `Path.cwd()` TS backend lookup, workspace ambiguity/truncation/unsupported completeness gaps, raw `int()` in `_parse_otel`, and regex/SBOM drift — all fixed and verified with regression tests.

**Overall Engineering Classification:** Ready for **initial public beta (`0.5.0b1`, `Development Status :: 4 - Beta`)**; repository remains **private** on GitHub and unpublished on PyPI pending explicit release approval.

---

## 2. Baseline vs. Final Measurements (Strictly Observed)

| Metric | Mission 4 (`e82a3da`) | Mission 5.1 (`0.5.0b1`) | Status / Evidence |
|---|---|---|---|
| Test Suite (`unittest discover`) | `257` tests (`1` skip) | **`276` tests (`275` pass, `1` skip)** | **0 failures** (Windows symlink skip) |
| Statement Coverage (Separate) | ~`88%` | **`93.35%` (`8,453 / 9,055`)** | **PASS** (`>= 90%`) |
| Branch Coverage (Separate) | ~`76%` | **`85.42%` (`3,328 / 3,896`)** | **PASS** (`>= 85%`) |
| TS/JS External (`eval_ts_external.py`) | Held-out F1 `0.8664` | **Held-out F1 `0.9600`, Overall `0.9632`, `0/67` unkFP** | **+9.36 pts** held-out F1 |
| Fresh Unseen Holdout (`eval_fresh.py`) | *Not built* | **`555` sites (`F1=0.9536`, `0/89` unkFP); `116` commits (`semAcc=0.8534`, `evPath=1.0000`, `0` err)** | **PASS** (`immer`/`ky`/`marked` `1.0000` F1) |
| Mutation Testing (`benchmarks/mutate.py`) | `64/64` (`100.0%`) | **`106/106` (`100.0%`) KILLED** | `survived=0, timeout=0, error=0` |
| Sustained Fuzzing (`benchmarks/fuzz.py`) | `5,000` runs (`1.13s`) | **`1,168,650` runs in `1,803.307s` (`371` rounds, `6.11 MB` peak, `0` fail)** | + `3,150` post-audit runs (`0` fail) |
| Multi-OS GitHub CI (`B-06`) | `NOT_EXECUTED` | **Run `46059044910` 8/8 GREEN** (`ubuntu`, `windows`, `macos` x `3.11`/`3.13`) | **RESOLVED** |
| Packaging & SBOM (`dist/`, `sbom.cdx.json`) | `0.1.0` `v3` | **`0.5.0b1` wheel + sdist `twine check PASSED`, clean venv installs, `v5` SBOM** | PyPI `butterfly-change-intelligence` available |

---

## 3. Critical-Module Coverage & Honest Limitations

Per-module separate coverage on `0.5.0b1` (`coverage run --branch`):
`tsadapter.py` `98.56%/96.51%`, `fusion.py` `99.51%/86.36%`, `gitutil.py` `97.60%/92.00%`, `policy.py` `96.00%/95.45%`, `uncertainty.py` `95.93%/90.52%`, `store.py` `94.30%/92.11%`, `architecture.py` `94.07%/90.48%`, `workspace.py` `92.62%/82.18%`, `evidence.py` `92.48%/82.49%`, `impact.py` `90.53%/86.43%`, `resolve.py` `88.24%/79.25%`.

Publicly disclosed limitations:
1. Structured randomized fuzzing is seed/grammar/mutation-based (`1.168M` inputs, `0` failures), not LLVM coverage-guided `atheris` (`DEFERRED_OUTSIDE_RELEASE_SCOPE`, zero C extensions).
2. Dynamic dispatch (`obj[k]()`, `import_module(var)`) and dynamic URLs stay explicitly unresolved (`PARTIAL`).
3. Fresh commit scenario evaluation measures semantic change classification (`85.34%`) and evidence-path validity (`100%`), distinct from labelled downstream consequence accuracy (`benchmarks/eval_corpus.py`).
4. Optional TypeScript/JavaScript analysis requires Node.js plus isolated `typescript@5.9.3`; without it, TS/JS files degrade explicitly to `PARTIAL`.
