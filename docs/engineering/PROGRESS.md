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

## Checkpoint 6 — Mission 2 (Phases 0–17: Semantic, Empirical, Safety & Scale Hardening)

- **Baseline & Governance (Phases 0–1):** Independently verified baseline (165 tests, 23 `butterfly/` modules / 8,298 lines, 81.4% coverage), updated `.gitignore` & `pyproject.toml`, verified outside-repo & spaces+Unicode CLI execution; initialized local Git `main`. Offline `pip install -e .` remains **BLOCKED (B-09)** due to absent `setuptools`.
- **Semantic Resolution v0.2 & Scoped Uncertainty (Phases 2–3):** Bumped `ADAPTER_VERSION = "0.2.0"`, fixed nested scopes, closures, re-exports, aliases, constructor/`super()`/`self.attr` tracking, type-annotated receiver inference (`INFERRED`/`POTENTIAL`), multi-method router prefixes, `star_import`/`ambiguous_receiver` honest unknowns, `DEF-0021` (`Blocking limitations N`), and `DEF-0008` (`--scope change` keeping global `PARTIAL` visible while evaluating change-scoped completeness).
- **Empirical Evaluation Laboratory (Phase 4):** Fixed `_apply_openapi()` build ordering (`DEF-0023`) and `from . import submodule` resolution (`DEF-0024`). Built `benchmarks/eval_corpus.py`, `docs/evaluation/corpus_manifest.json` (external public GitHub clones marked `BLOCKED`, B-07), and 247 independently AST-verified call-site labels (`docs/evaluation/call_site_labels.json`).
  - `python benchmarks/eval_corpus.py`: 247 call sites **P=0.9931 / R=0.9796 / F1=0.9863** (`butterfly-held`: P=0.9836, R=1.0000); 32 scenarios **P=1.0000 / R=0.9000 / F1=0.9474** (4/4 formatting zero-FP, 4/4 scope accuracy) vs 4 baselines (`direct_only` F1=0.8679, `naive_transitive` F1=0.7241, `file_level` F1=0.6774, `module_import` F1=0.5490).
- **Verification, Profiling & Hardening (Phases 5–13):**
  - Added BFS shortest-distance / Tarjan SCC oracles and adversarial `semdiff` tests (`test_graph_algorithms.py`, `test_semdiff.py`, `test_properties.py`).
  - Profiled (`cProfile`/`tracemalloc`), fixed `FactCache` `facts_from_dict` loss of Phase 2 fields (`DEF-0025`), batched SQLite commits, and indexed `_by_short_name` (`DEF-0028`, cutting 68-file self-host build from 12.510s profiled to 4.375s / 17.9 MB).
  - Mutation campaign (`python benchmarks/mutate.py`): **19/20 (95.0%) KILLED** across isolated sandbox copies; killed 3 uncovered mutants (`M04`, `M08`, `M15`), 1 defensive-invariant survivor (`M03`).
  - Fuzz campaign (`python benchmarks/fuzz.py --iterations 1000`): **4,000 executions in 0.989 s, 0 failures**; suppressed `SyntaxWarning` on hostile Python syntax and fixed terminal C1/bidi/newline & `report.py` sanitization (`DEF-0026`).
  - Coverage & Security (`tests/test_discovery_git_engine.py`, `tests/test_security.py`): fixed anchored `.gitignore` (`DEF-0027`), scrubbed ambient `GIT_DIR`/`GIT_EXTERNAL_DIFF`, generated CycloneDX 1.5 JSON SBOM (`docs/sbom.cdx.json`).
  - 1M-node scaling (`python benchmarks/scale_1m.py`): linear scaling up to **1,000,000 nodes / 999,999 edges** (`26.935 s` build, `1,384.8 MB` peak traced memory, `1.31 ms` reverse BFS, `5.864 s` SCC).
  - Final suite verification: `python -m compileall -q butterfly` (exit 0), `python -m unittest discover -s tests -t .` (**Ran 208 tests in 76.916s, OK (skipped=1)**), `python benchmarks/coverage.py` (**84.3%, 6412/7604**; `engine` 91.1%, `policy` 93.3%, `impact` 93.1%, `semdiff` 92.0%, `report` 95.3%, `model` 90.3%, `testimpact` 91.9%), 15/15 E2E developer CLI journeys passed.
