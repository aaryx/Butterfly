# Continuation

Everything needed to resume this project cleanly without re-deriving context.

## 1. State of the tree

- `butterfly/` — version `0.5.0b2` (`ADAPTER_VERSION = "0.5.1"`), zero third-party runtime Python dependencies, hardened Python + optional isolated TypeScript/JavaScript Compiler API backend (`typescript@5.9.3` Apache-2.0; untrusted `cwd` lookup removed), hardened runtime evidence & fusion (`evidence.py`, `fusion.py`), multi-repo workspace federation (`workspace.py` with ambiguity/error/unsupported completeness enforcement), architectural governance (`architecture.py`), and bounded evolution history (`evolution.py`).
- `tests/` — **`278` tests** (`unittest`: `277` passed, `1` documented Windows symlink privilege skip).
- `fixtures/` — `butterfly-commerce-lab`, `butterfly-polyglot-commerce-lab`, and multi-repo `butterfly-distributed-commerce-lab`.
- `benchmarks/` — `bench.py`, `coverage.py`, `eval_corpus.py`, `eval_external.py` (`320` Py sites), `eval_ts_external.py` (`367` TS/JS sites, held-out F1 `0.9600`), `eval_fresh.py` (`555` unseen sites F1 `0.9536`, `116` commits untouched `0.8534` / post-remediation `0.8793`), `eval_test_selection.py`, `mutate.py` (`106/106 = 100.0%` killed), `fuzz.py` (`1,285,200` inputs in `1,802.689s`, `0` failures), `scale_1m.py` (`763.5 MB` peak at 1M chain nodes).
- `docs/engineering/DEFECT_REGISTER.md` — `DEF-0001..0036` + Mission 5.1 independent-audit fixes all resolved (`0` open critical/high defects).

## 2. Verify before changing anything

```bash
.\.venv\Scripts\python.exe -m compileall -q butterfly
.\.venv\Scripts\python.exe -m coverage run --branch --source=butterfly -m unittest discover -s tests -t .
.\.venv\Scripts\python.exe benchmarks/mutate.py
.\.venv\Scripts\python.exe benchmarks/fuzz.py --minutes 2.0 --iterations 600
.\.venv\Scripts\python.exe benchmarks/eval_fresh.py --sites-only
```

## 3. Remaining action

1. **Final Release Tag / Public Release (if explicitly authorized later):** keep `https://github.com/aaryx/Butterfly.git` **private** until publication is explicitly approved; do not publish to PyPI without separate authorization.
