# Progress log

Newest last. Every entry records the command that established the result.

## Checkpoint 0 — environment

- Audited OS (Windows 11), shell (Git Bash), Python 3.14.3, Git 2.56, Node 24,
  Bun 1.4.2. No Rust toolchain (`cargo --version` → not found), no pytest, no
  coverage/mutation/fuzz tooling.
- Workspace contained 140 skills duplicated into `skills/` and `.agents/skills/`,
  a `skills-lock.json` (v2, 140 pinned entries), and nothing else.
- **Not a Git repository**; no `git init` was performed (that is the user's
  decision) and nothing was committed or pushed.

## Checkpoint 1 — Milestone A vertical slice

Implemented `butterfly/` (discovery, source snapshots, `ast` extraction, resolver,
graph, semantic diff, impact, uncertainty, policy, store, engine, report, CLI) and
`fixtures/butterfly-commerce-lab` (21 analysed files).

- `python -m unittest discover -s tests -t .` → `Ran 104 tests ... OK` at this
  checkpoint.
- Baseline on the fixture: 96 nodes / 154 edges; 42 call sites → 26 edges
  (61.9%); status `PARTIAL` (dynamic SQL + dynamic API consumer).

## Checkpoint 2 — defects found by end-to-end runs

Each of these was caught by running the tool, not by reading it. All fixed with a
regression test (details in `DEFECT_REGISTER.md`):

1. reverse path reconstruction used `edge.src` → every finding had an empty path;
2. `self`/`cls` treated as locals → no method edges;
3. first-party missing imports became "external";
4. path-prefix exclusions excluded sibling directories;
5. endpoint identity included the source path → duplicate endpoint entities;
6. `INSERT` column order not preserved;
7. declared columns had no location → evidence could not cite the schema;
8. config keys keyed per file → a rename looked like an unrelated addition;
9. `cache clear` guard was bypassable;
10. `.env` classified unsupported (dotfile, no extension).

## Checkpoint 3 — Phase 17 test expansion

Added `tests/test_cli.py`, `tests/test_simulate.py`, `tests/test_security.py`,
`tests/test_properties.py`.

- First run: 5 failures + 1 error, all real:
  - `doctor` raised `AttributeError: 'Namespace' object has no attribute 'format'`
    (missing `--format` registration) → fixed, exit 3 was correct for an internal
    error but the command was broken;
  - `cache status` created the cache file it reported on → status is now read-only;
  - analysis left `?? .butterfly/cache.sqlite3` in `git status` → the store now
    writes `.butterfly/.gitignore` (`*`);
  - `"/etc"` and `C:foo` roots passed the Windows escape check → drive-relative and
    POSIX-absolute forms are rejected;
  - `.env` was not analysed at all → dotfile language detection;
  - a randomised edit sequence committed an empty commit → test now skips no-op
    commits.
- After repairs: `Ran 165 tests ... OK (skipped=1)`.
- One test was corrected after inspection rather than the code: the secret-hygiene
  test asserted a key that already existed in the base graph, so it exercised no
  change; it now uses a key unique to the `.env` fixture. This is a test fix with a
  stated reason, not a weakened assertion.

## Checkpoint 4 — performance and coverage

- `python benchmarks/bench.py --sizes 1000 10000 100000` → table in
  `docs/PERFORMANCE.md`. Fixture pipeline: cold 0.560 s, warm 0.344 s, no-cache
  0.410 s, 7 findings.
- `python benchmarks/coverage.py` → 165 tests, **81.4%** statement coverage
  (5 231 / 6 424), after adding an in-process CLI replay so `cli.py` is measured
  (subprocess runs are invisible to `trace`).
- `util.py` measures 0% (DEF-0017): a harness artefact, reported rather than
  adjusted.

## Checkpoint 5 — documentation and release preparation

- Wrote the specification, research, evaluation and engineering documents listed in
  `README.md`; every numeric claim carries its command and machine.
- Wrote `AGENTS.md`, `README.md`, `LICENSE` (Apache-2.0), `NOTICE`, `SECURITY.md`,
  `CONTRIBUTING.md`, `CHANGELOG.md`, `.gitignore`, CI workflows and three
  project-specific skills (43 Markdown documents in `docs/`).
- Ran the README quick start verbatim. It exposed two real problems, both fixed:
  (a) the fixture is not a Git repository, so `--base HEAD~1` could not work in
  place — the README now inspects it read-only and builds a two-commit copy;
  (b) `python -m butterfly` does not resolve outside the checkout, and
  `pip install -e .` fails because `setuptools` is absent (B-09) — the README now
  documents the verified method and marks the install path as unverified.
- Final verification: `python -m compileall -q butterfly` → exit 0;
  `python -m unittest discover -s tests -t .` → `Ran 165 tests ... OK (skipped=1)`;
  `analyze` on the two-commit copy → 2 callers, endpoint, 2 workflows, 3 tests;
  `check --strict` → exit 4; `check` → exit 0; `explain IMPACT-0001` → real edge and
  location. Generated cache/index artefacts removed from the fixture afterwards and
  the suite re-run green.

## P0-05 — skill use demonstration (non-destructive)

Per the Phase 0 acceptance criterion ("the agent can demonstrate actual skill use
through a small non-destructive task"):

- `systematic-debugging` was applied to the failing `doctor` command: reproduce
  (run it), isolate (the traceback named `args.format`), hypothesise (the parser
  never added `--format` for `doctor`), fix, re-run, verify by full suite.
- `property-based-testing` was applied to the incremental-equivalence invariant:
  randomised edit sequences with fixed seeds, comparing canonical documents.
- `open-sourcing` and `unslop-writing` guided README structure; the skill's
  anti-marketing rule is why the README has a "limitations" section above the
  roadmap.

No skill script was executed.
