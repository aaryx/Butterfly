# Continuation

Everything needed to resume this project without re-deriving context.

## 1. State of the tree

- `butterfly/` — 23 modules, 9,662 lines, zero runtime dependencies, `ADAPTER_VERSION = "0.2.0"`.
- `tests/` — 16 files (`14` `test_*.py`), 3,209 lines, 208 tests (`unittest`; 207 passed, 1 documented symlink skip on Windows).
- `fixtures/` — Commerce Lab (21 analysed files) + 7 scenario overlays.
- `benchmarks/` — `bench.py` (performance), `coverage.py` (84.3% statement coverage), `eval_corpus.py` (247 call sites + 32 scenarios), `mutate.py` (19/20 = 95.0%), `fuzz.py` (4,000 runs, 0 failures), `scale_1m.py` (1M-node chain).
- `docs/` — 43 Markdown files + `corpus_manifest.json`, `call_site_labels.json`, `sbom.cdx.json`.
- Git repository initialized locally on `main` (never pushed). Third-party skills excluded via `.gitignore`.

## 2. Verify before doing anything

```bash
cd /d/Project/Butterfly
python -m unittest discover -s tests -t .      # expect: Ran 208 tests ... OK (skipped=1)
python benchmarks/coverage.py                  # expect: ~84.3% (6412/7604)
python benchmarks/mutate.py                    # expect: 19/20 (95.0%)
python benchmarks/fuzz.py --iterations 1000    # expect: 4000 executions, failures=0
python benchmarks/eval_corpus.py               # expect: 247 sites P=0.9931 R=0.9796; 32 scenarios P=1.0000 R=0.9000
```

If the suite does not pass, stop and fix that first: do not build on a red tree.

## 3. Remaining backlog in priority order

1. **Linux / macOS CI execution (B-06):** push to an authorized Git remote / run GitHub Actions matrix.
2. **Offline / environment packaging (B-09):** install `setuptools` + `build` in `.venv` and verify `pip install -e .`, wheel build, and `butterfly` console script.
3. **External open-source repository corpus (B-07):** clone and annotate public Python repositories once authorized.
4. **DEF-0007:** filter container kinds (`module`/`repository`) from headline findings while keeping them in explanations (requires ADR).
5. **Remaining FN-11..FN-14 & coverage gaps:** ternary `IfExp`, chained `Runner().execute()`, event forward traversal, `discovery.py`/`gitutil.py`/`resolve.py` >=90% branch & statement coverage.
6. **Rust port** (blocked, B-01): wait until Python oracle passes external corpus + Linux/macOS CI + packaging.

## 4. Non-negotiable invariants (do not regress)

1. Containment edges never propagate.
2. Severity is impact, never confidence; no probabilities.
3. Unresolved references stay unresolved and are counted.
4. `PARTIAL` cannot pass a strict gate.
5. Incremental == full rebuild (facts-only cache).
6. No repository code execution, no network, no shell interpolation.
7. Identifier stability: same input → identical ids, paths and order.

Each has a named test in `MASTER_PLAN.md` / `DEFECT_REGISTER.md`; if you change an
invariant, change the ADR first.

## 5. Known traps

- The acceptance fixture is permanently `PARTIAL` (dynamic SQL + dynamic consumer),
  so **any** analysis of it exits 4 under `--strict`. Tests rely on that; do not
  "fix" it by weakening the fixture.
- `benchmarks/coverage.py` reports `util.py` at 0% (harness artefact, DEF-0017).
  Do not adjust the number; fix the harness if it matters.
- Windows path handling: `os.path.isabs("/etc")` is False on Windows; the
  configured-root check handles drive-relative and POSIX-absolute forms explicitly.
  Do not simplify it back to `isabs`.
- Git snapshots read blobs with `git cat-file --batch`; never switch to reading the
  working tree for a committed revision.

## 6. If the session/context ends

The authoritative state is: this file + `PROGRESS.md` + `BLOCKERS.md` +
`RELEASE_GATES.md` + the test suite. No claim in the docs is valid unless the
corresponding command still passes — re-run it.
