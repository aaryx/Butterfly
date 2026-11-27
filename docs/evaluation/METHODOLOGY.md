# Evaluation methodology

## What is being measured

Butterfly makes three kinds of claim, and they need different evidence:

| Claim | Evidence type |
|---|---|
| Graph algorithms are correct | oracle comparison on random graphs (pass/fail, exact) |
| Supported semantic cases are classified correctly | labelled fixture scenarios with asserted consequence sets |
| Real-world precision/recall | **not measured in this release** — see §6 |

Nothing here is a calibrated probability. The evaluation answers "does the tool do
what it documents on known inputs", not "how often is it right in the wild".

## 1. Ground truth construction

Ground truth comes from **hand-written expectations attached to fixtures**, not
from Butterfly output:

- `tests/test_scenarios.py` asserts, per scenario, which entities must be reported
  affected, which must **not** be reported (false-positive guards), which change
  categories must appear, which tests must be selected and which policy verdict
  must result.
- The negative assertions are as important as the positive ones: e.g. in
  `database-column-removed`, `app.services.payments.process_payment` must **not**
  appear (it touches a different table); in `dynamic-plugin`,
  `app.services.inventory.reserve` must **not** be reported since no static edge
  exists.

Ground truth therefore predates the measurement run and cannot be fitted to it.
The fixtures themselves are synthetic; their expected sets were designed from the
scenario description, then implemented as tests.

## 2. Fixture scenarios

| Scenario | Change | Purpose |
|---|---|---|
| `signature-change` | required parameter removed from a service function | callers, tests, workflows, evidence paths |
| `api-response-field-removed` | response field dropped from OpenAPI + handler | contract break, known consumer, unknown dynamic consumer |
| `database-column-removed` | column dropped from schema and writer | SQL readers/writers, tests, no cross-table bleed |
| `config-key-rename` | configuration key renamed | stale reader detection, declaration vs reference |
| `dynamic-plugin` | plugin resolved via `importlib` + `getattr` | explicit uncertainty, strict policy refuses |
| `formatting-only` | comments/whitespace only | no invented behavioural change |
| `dependency-cycle` | mutual import cycle | termination and determinism |

Every scenario is a real two-commit Git history created by
`tests/support.py::build_repo`, so the measured path is the user's path
(snapshot selection → graphs → diff → impact → policy → report).

## 3. Metrics used

- **Consequence recall** — proportion of ground-truth affected entities reported.
  Reported per scenario, with the ground-truth set listed.
- **Consequence precision** — proportion of reported entities that are in the
  ground-truth set *or* are defensibly derivable (documented separately, because
  Butterfly deliberately reports more than the asserted minimum: e.g. enclosing
  modules and workflows). Unasserted consequences are listed so a reviewer can
  judge them rather than trusting a number.
- **False positives** — reported entities with no relationship to the change.
  These are defects.
- **False negatives** — ground-truth entities not reported. These are critical
  defects.
- **Unknown rate** — blocking limitations per analysis; reported, never suppressed.
- **Determinism** — identical findings and ids across repeated runs.
- **Test-selection recall** — measured only on fixtures where the ground-truth
  selected test set is hand-written. Not measured against executed suites.

## 4. Baselines

Declared, but **not run** in this release, because implementing them faithfully
would require a second analyser:

| Baseline | Description |
|---|---|
| File-level traversal | report files importing a changed file (the Nx-style baseline) |
| Module-level traversal | report modules importing a changed module |
| Direct-symbol only | report only direct callers, no transitivity |
| Full transitive closure | report everything reachable ignoring edge kinds |

`docs/evaluation/COMPETITOR_BENCHMARK.md` explains why no head-to-head numbers are
published: no surveyed competitor can be run on these fixtures in this environment
(none is installed, and installing one is an unverified third-party dependency).

## 5. Reproducibility

Every number in `ACCURACY_REPORT.md` is produced by:

```bash
python -m unittest discover -s tests -t .     # 165 tests
python benchmarks/bench.py                    # performance
python benchmarks/coverage.py                 # statement coverage
```

and the scenario tables come from a direct `engine.analyze_repository` call on the
built fixture repository with `mode="base-head", base="HEAD~1", head="HEAD"`,
`use_cache=False`.

## 6. What is not measured, and why

1. **Real-repository accuracy.** No held-out corpus of public repositories with
   annotated change impact was assembled in this run. Assembling one honestly
   requires per-change human annotation; generating "ground truth" from Butterfly
   itself is forbidden. Status: **NOT_STARTED / BLOCKED on annotation effort**.
2. **Precision/recall at scale.** Without (1), any number would be fabricated.
3. **Test-selection recall against executed suites.** Butterfly does not execute
   tests; measuring recall would require running the analysed repository's suite,
   which the mission forbids by default.
4. **Mutation score.** No mutation-testing tool is installed and writing an
   equivalent one was out of scope for this run; the critical-logic tests are
   design-reviewed instead (`docs/engineering/DEFECT_REGISTER.md` records which
   mutations are covered by which test, as a manual exercise).

This section exists so the absence of numbers cannot be mistaken for good numbers.
