# Continuation

Everything needed to resume this project cleanly without re-deriving context.

## 1. State of the tree

- `butterfly/` — zero third-party runtime Python dependencies, `ADAPTER_VERSION = "0.5.1"`, hardened Python + optional isolated TypeScript/JavaScript Compiler API backend (`typescript@5.9.3` Apache-2.0, nested scopes, optional chaining, guarded checker resolution, `FactCache` + `backend doctor`) + hardened runtime evidence & fusion (`evidence.py`, `fusion.py`) + multi-repo workspace federation (`workspace.py`) + architectural governance (`architecture.py`) + bounded evolution history (`evolution.py`).
- `tests/` — **`275` tests** (`unittest`: `274` passed, `1` documented Windows symlink privilege skip), including `test_evidence_fusion.py`, `test_workspace.py`, `test_architecture_evolution.py`, `test_distributed_lab.py`, `test_packaging.py`, `test_coverage_branches.py`, `test_branch_completion.py`, `test_developer_journeys.py`, `test_ci_simulations.py`, `test_performance_retention.py`.
- `fixtures/` — `butterfly-commerce-lab`, `butterfly-polyglot-commerce-lab`, and multi-repo `butterfly-distributed-commerce-lab`.
- `benchmarks/` — `bench.py`, `coverage.py`, `eval_corpus.py`, `eval_external.py` (`320` Py call sites + `52` commits), `eval_ts_external.py` (`367` TS/JS call sites + `51` commits, held-out F1 `0.9600`), `eval_fresh.py` (`555` unseen call sites across 7 repos F1 `0.9536`, `116` commits), `eval_test_selection.py`, `mutate.py` (`106/106 = 100.0%` killed), `fuzz.py` (`78,750` runs / `120.011s`, `0` failures), `scale_1m.py` (`763.5 MB` peak at 1M chain nodes).
- `docs/engineering/DEFECT_REGISTER.md` — `DEF-0001..0036` all fixed/dispositioned (`0` open defects).

## 2. Verify before changing anything

```bash
.\.venv\Scripts\python.exe -m compileall -q butterfly
.\.venv\Scripts\python.exe -m coverage run --branch --source=butterfly -m unittest discover -s tests -t .
.\.venv\Scripts\python.exe benchmarks/mutate.py
.\.venv\Scripts\python.exe benchmarks/fuzz.py --minutes 2.0 --iterations 600
.\.venv\Scripts\python.exe benchmarks/eval_fresh.py --sites-only
```

## 3. Remaining action

1. **Hosted Linux / macOS / Windows CI execution (B-06):** push `main` (pending explicit user approval) to private GitHub repo `https://github.com/aaryx/Butterfly.git`, monitor `.github/workflows/ci.yml` across `ubuntu-latest`, `windows-latest`, and `macos-latest`, and record run results in `BLOCKERS.md` and `RELEASE_GATES.md`.
