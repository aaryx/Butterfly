# Continuation

Everything needed to resume this project cleanly without re-deriving context.

## 1. State of the tree

- `butterfly/` — zero third-party runtime Python dependencies, `ADAPTER_VERSION = "0.5.0"`, core stdlib Python engine + optional isolated TypeScript/JavaScript Compiler API backend (`typescript@5.9.3` Apache-2.0, `FactCache` + `backend doctor`) + runtime evidence & multi-source fusion (`evidence.py`, `fusion.py`) + multi-repo workspace federation (`workspace.py`) + declarative architectural governance (`architecture.py`) + bounded evolution history (`evolution.py`).
- `tests/` — `257` tests (`unittest`: `256` passed, `1` documented Windows symlink privilege skip), including `test_evidence_fusion.py`, `test_workspace.py`, `test_architecture_evolution.py`, `test_distributed_lab.py`, `test_packaging.py`, `test_coverage_branches.py`.
- `fixtures/` — `butterfly-commerce-lab`, `butterfly-polyglot-commerce-lab`, and multi-repo `butterfly-distributed-commerce-lab`.
- `benchmarks/` — `bench.py`, `coverage.py`, `eval_corpus.py`, `eval_external.py` (`320` Py call sites + `52` commits), `eval_ts_external.py` (`367` TS/JS call sites + `51` commits), `mutate.py` (`64/64 = 100.0%` killed), `fuzz.py` (`5,000` runs, `0` failures), `scale_1m.py` (`763.5 MB` peak at 1M chain nodes).
- `docs/engineering/DEFECT_REGISTER.md` — `DEF-0001..0036` all fixed/dispositioned (`0` open defects).

## 2. Verify before changing anything

```bash
.\.venv\Scripts\python.exe -m compileall -q butterfly
.\.venv\Scripts\python.exe -m coverage run --branch --source=butterfly -m unittest discover -s tests -t .
.\.venv\Scripts\python.exe -m coverage report -m
.\.venv\Scripts\python.exe benchmarks/mutate.py
.\.venv\Scripts\python.exe benchmarks/fuzz.py --iterations 1000
```

## 3. Remaining backlog in priority order

1. **Linux / macOS CI execution (B-06):** push to an authorized Git remote / run `.github/workflows/ci.yml` across `ubuntu-latest` and `macos-latest`.
2. **Branch coverage >=90% across newer Mission 4 modules:** raise branch coverage on `fusion.py` (67%), `cli.py` (72%), `architecture.py` (76%), `evidence.py` (76%), `workspace.py` (76%), and `resolve.py` (83%).
3. **Hostile-input & runtime telemetry expansion:** expand schema support (e.g. protobuf / GraphQL / SQL schema migrations across workspace repos) while preserving strict non-execution and honest uncertainty invariants.
