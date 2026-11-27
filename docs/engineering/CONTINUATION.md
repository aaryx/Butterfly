# Continuation

Everything needed to resume this project without re-deriving context.

## 1. State of the tree

- `butterfly/` — 24 modules, ~8 300 lines, zero runtime dependencies.
- `tests/` — 13 test modules, ~2 100 lines, 165 tests (`unittest`).
- `fixtures/` — one commerce lab (21 analysed files) + 7 scenario overlays.
- `benchmarks/` — `bench.py` (performance), `coverage.py` (statement coverage).
- `docs/` — vision, product, architecture, domain/graph models, CLI spec, analysis
  contract, language support, threat model, policy rules, roadmap, ADRs 0001–0005,
  research, evaluation, engineering logs.
- Not a Git repository. Nothing has been committed or pushed.

## 2. Verify before doing anything

```bash
cd /d/Project/Butterfly
python -m unittest discover -s tests -t .      # expect: Ran 165 tests ... OK (skipped=1)
python benchmarks/bench.py --skip-pipeline     # expect: table, no exception
python -m butterfly --path fixtures/butterfly-commerce-lab status
```

If the suite does not pass, stop and fix that first: do not build on a red tree.

## 3. Next tasks in priority order

1. **DEF-0008 (highest value):** make blocking limitations scoped or allow-listable
   so a repository with one dynamic construct can use `--strict`. Design constraint:
   never let an allow-list turn an unknown into a "safe" verdict silently — an
   allow-list entry must appear in the report with its justification and expiry.
2. **DEF-0007:** filter container kinds (module/file) from headline findings while
   keeping them in explanations. Requires a product decision recorded in an ADR.
3. **Rename detection hardening:** require body-hash equality *and* import-graph
   agreement before flagging a rename; add a fixture with two same-body functions.
4. **YAML/Toml depth:** implement a documented subset parser (keys only) for YAML
   configuration and OpenAPI, refusing what it cannot parse; add negative tests.
5. **Framework breadth:** Django/DRF routes, Celery publishers, SQLAlchemy models.
6. **Rust port** (blocked, B-01): start with graph + cache; use
   `python benchmarks/bench.py --json` and the fixtures as the conformance oracle.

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
