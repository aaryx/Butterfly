# Continuation

Everything needed to resume this project without re-deriving context.

## 1. State of the tree

- `butterfly/` — zero third-party runtime Python dependencies, `ADAPTER_VERSION = "0.5.0"`, core stdlib Python engine + optional isolated TypeScript/JavaScript Compiler API backend (`.butterfly-backends/ts/`, `typescript@5.9.3` Apache-2.0, never executing repository code).
- `tests/` — `237` tests (`unittest`: `236` passed, `1` documented Windows symlink privilege skip), including `test_packaging.py`, `test_adapters.py`, `test_typescript.py`, `test_cross_language.py`, `test_behavioral_and_contracts.py`, `test_compare_slice.py`, and `test_polyglot_lab.py`.
- `fixtures/` — `butterfly-commerce-lab` + 7 scenario overlays + flagship 3-service `butterfly-polyglot-commerce-lab`.
- `benchmarks/` — `bench.py`, `coverage.py` (`84.8%`), `eval_corpus.py` (`32` Git scenarios F1=`0.9831`), `eval_external.py` (`320` external call sites F1=`0.9774` + `52` historical commits `semAcc=0.9808`), `mutate.py` (`32/32 = 100.0%`), `fuzz.py` (`4,500` runs, `0` failures), `scale_1m.py` (`929.2 MB` peak at 1M chain nodes + 7 shapes).
- Local Git branch `main` (never pushed remotely). `.venv/`, `.butterfly-backends/`, `.eval-corpus/`, and third-party skills are excluded via `.gitignore`.

## 2. Verify before changing anything

```bash
.\.venv\Scripts\python.exe -m compileall -q butterfly
.\.venv\Scripts\python.exe -m unittest discover -s tests -t .
.\.venv\Scripts\python.exe benchmarks/coverage.py
.\.venv\Scripts\python.exe benchmarks/mutate.py
.\.venv\Scripts\python.exe benchmarks/fuzz.py --iterations 1000
.\.venv\Scripts\python.exe benchmarks/eval_external.py
```

## 3. Remaining backlog in priority order

1. **Linux / macOS CI execution (B-06):** push to an authorized Git remote / run `.github/workflows/ci.yml` across `ubuntu-latest` and `macos-latest`.
2. **Module-level precision (DEF-0007):** filter or downgrade container kinds (`module`/`repository`) in headline findings via ADR.
3. **Module statement coverage >=90%:** raise `gitutil.py` (75.8%), `discovery.py` (77.7%), `services.py` (77.7%), `tsadapter.py` (78.5%), `cli.py` (78.9%), and `resolve.py` (83.2%) to >=90%.
4. **Rust port (B-01):** deferred; Python oracle + slotted graph (`929.2 MB` at 1M chain nodes, `< 2 ms` bounded BFS) remains the authoritative engine.

## 4. Non-negotiable invariants

1. Never execute analysed repository code (Python or TS/JS).
2. Containment edges (`defines`, `contains`) never propagate.
3. Unknown stays unknown (`PARTIAL` never passes `--strict`; `compare` warns when smaller radius masks higher uncertainty).
4. Incremental == full rebuild (facts-only cache; `ADAPTER_VERSION` keyed).
5. No network calls in product; secret values redacted in `slice --include-source` and omitted from reports.
6. Identifier stability and byte-deterministic JSON output.
