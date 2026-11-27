# Butterfly Engineering Excellence Report (Mission 5 — Project Phoenix)

**Project:** Butterfly (`0.5.0-phoenix`, local branch `main`)  
**Scope:** Local-first, deterministic, stdlib-only core Python (`>=3.11`) + optional isolated non-executing Node/TypeScript Compiler API (`typescript@5.9.3`), bounded runtime evidence fusion, multi-repository workspace federation, architectural governance, and historical evolution on **Windows 11**.

---

## 1. Executive Verdict

Mission 5 (**Project Phoenix**) focused purely on empirical truthfulness, hardening, recall remediation without sacrificing soundness, adversarial verification, and release readiness under strict constitution invariants:

- **Zero repository code execution** across Python, TypeScript/JavaScript (`ts.CompilerHost`), malicious `tsconfig.json` `compilerOptions.plugins`, evidence parsers, and workspace manifests.
- **Zero third-party Python runtime dependencies** (`dependencies = []` in `pyproject.toml`); `coverage==7.17.5`, `build`, `setuptools`, and `twine` remain isolated dev/build tools in `.venv/`.
- **Separate coverage discipline:** measured **93.14% statement (`8,420/9,040`)** and **85.17% branch (`3,308/3,884`)** separately rather than substituting a combined percentage.
- **Honest unexecuted gate tracking (`B-06`):** hosted GitHub Actions CI across `ubuntu-latest`, `windows-latest`, and `macos-latest` (`https://github.com/aaryx/Butterfly.git`, `isPrivate: true`) is configured and ready but remains `NOT_EXECUTED` pending explicit user approval to push `main`.

**Overall Engineering Classification:** Hardened, empirically validated distributed polyglot beta on Windows (`0` open defects, `0` unknown false positives across `156+` unseen dynamic call sites); multi-OS release candidate promotion awaits hosted Linux/macOS CI execution (`B-06`).

---

## 2. Baseline vs. Mission 5 Final Measurements (Strictly Observed)

| Metric | Mission 4 (`e82a3da`) | Mission 5 Final | Delta / Status |
|---|---|---|---|
| Test Suite (`unittest discover`) | `257` tests (`1` skip) | **`275` tests (`274` pass, `1` skip)** | **+18 tests**, `0` failures (`189.575s` under branch cov) |
| Statement Coverage (Separate) | ~`88%` | **`93.14%` (`8,420/9,040`)** | Cleared `>=90%` target |
| Branch Coverage (Separate) | ~`76%` | **`85.17%` (`3,308/3,884`)** | Cleared `>=85%` target |
| TS/JS External Corpus (`eval_ts_external.py`, `367` sites) | Held-out F1 `0.8664` | **Held-out F1 `0.9600`, Overall `0.9632`, `0/67` unkFP** | **+9.36 pts** held-out F1; commit `semAcc=0.9804` |
| Fresh Unseen Holdout (`eval_fresh.py`, `7` repos, `555` sites) | *Not yet built* | **`P=0.9661, R=0.9415, F1=0.9536`, `0/89` unkFP; `116` commits** | `immer`/`ky`/`marked` `1.0000` F1; `0` parse errors |
| Mutation Score (`benchmarks/mutate.py`) | `64/64` (`100.0%`) | **`106/106` (`100.0%`) KILLED** | `+42` mutants (`survived=0, timeout=0, error=0`) |
| Sustained Fuzzing (`benchmarks/fuzz.py --minutes 2.0`) | `5,000` runs (`1.133s`) | **`78,750` runs in `120.011s`, `3.82 MB` peak, `0` failures** | Added SQLite cache & TS protocol fuzzing |
| Test Selection Eval (`benchmarks/eval_test_selection.py`) | *Not yet built* | **`all_safe=true`, `mean_recall=1.0`, `mean_precision=1.0` (`2.45s`)** | Verified localized reduction & full-suite triggers |
| 1M-Node Chain Scale (`scale_1m.py`) | `763.5 MB`, `24.092s` | **`763.5 MB` peak, `28.235s` build, `0.00029s` BFS, `5.455s` SCC** | + retention test (`< 8 MB` growth over 8 runs) |
| Packaging & Upgrade (`test_packaging.py`, `dist/`) | Clean wheel pass | **Wheel + sdist `twine check PASSED` + legacy cache upgrade PASS** | SHA-256 recorded for both artifacts |
| Security & SBOM (`THREAT_MODEL.md`, `sbom.cdx.json`) | CycloneDX `v3` | **Red-team bypass tests PASS (`20` tests) + CycloneDX `v4`** | Consolidated URL/bearer secret redaction in `util.py` |
| Hosted Multi-OS CI (`B-06`) | `NOT_EXECUTED` | **Awaiting push approval to `https://github.com/aaryx/Butterfly.git`** | `.github/workflows/ci.yml` configured with TS backend |

---

## 3. Nine-Role Engineering Review Assessment

1. **Compiler & PL Analysis:** Nested TS `FunctionDeclaration`, arrow parameter locals, and optional chaining lifted unseen TS held-out F1 to `0.9600` (`0.9655` across `286` fresh unseen TS sites) while keeping `0` unknown false positives (`0/89` fresh + `0/67` external).
2. **Distributed Systems & Federation:** `workspace.py` enforces `realpath` containment, deterministically deduplicates cross-repo bridges, and flags `ambiguous_package_owner` as blocking unresolved (`PARTIAL`).
3. **Architecture & Evolution:** `architecture.py` handles normalized POSIX/Windows path selectors and surfaces resolved violations via `butterfly architecture explain`.
4. **Runtime Evidence & Fusion:** Strict integer validation (`E_EVIDENCE_SCHEMA`), consolidated secret redaction in attributes, conflict guards (`_node_matches_name`), and deterministic deduplication preserve telemetry trustworthiness without inflating static confidence.
5. **Security Engineering:** Red-teamed drive-relative (`C:relative`), UNC (`\\server\share`), malicious `tsconfig.json` `compilerOptions.plugins` + `extends` escapes, and URL query/bearer secrets (`tests/test_security.py`).
6. **QA, Mutation & Fuzzing:** `106/106` mutants killed, `78,750` sustained fuzz executions (`0` failures, `3.82 MB` peak), separate `93.14%` statement & `85.17%` branch coverage.
7. **Performance & Reliability:** Repeated 8-cycle workspace/index/analysis/evidence soak shows `< 8 MB` heap retention growth and `< 64 MB` peak (`test_performance_retention.py`); 1M chain verified at `763.5 MB`.
8. **Release & Packaging Engineering:** Clean `sdist` and `wheel` pass `twine check`, legacy v0.1/v0.3 cache upgrades invalidate safely without crash, and CI workflows are pinned and cross-OS ready.
9. **Developer Experience:** End-to-end tests verify all 12 core developer workflows (`test_developer_journeys.py`), shallow clone / scoped PR gates (`test_ci_simulations.py`), `flagship_demo.py`, and community governance templates.

---

## 4. Remaining Gate Before Final Release Tag

1. **Execute Hosted CI (`B-06`):** Obtain explicit user approval to `git push -u origin main` to private repo `https://github.com/aaryx/Butterfly.git`, observe `.github/workflows/ci.yml` pass across `ubuntu-latest`, `windows-latest`, and `macos-latest`, and record run URLs in `docs/engineering/BLOCKERS.md` and `RELEASE_GATES.md`.
