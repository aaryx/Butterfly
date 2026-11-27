# False positive register

A false positive is a reported consequence with **no** relationship to the change.
A report that is *technically true but low-information* is registered separately as
a precision defect — it is not the same failure, and conflating them hides the
real problems.

## Confirmed false positives

| ID | Scenario | Reported | Why it is wrong | Status |
|---|---|---|---|---|
| — | — | none found | — | — |

No confirmed false positive was found in the labelled scenarios or the 32-scenario
Phase 4 change-impact evaluation (`guard_FP = 0/32`, formatting zero-FP `4/4`).
On the 247 hand-labeled call sites, 1 line-granularity label mismatch was
observed at `butterfly/engine.py:203` where builtin `len(...)` shares line 203
with the resolved inner call `gitutil.untracked_files(root)`. The false-positive
guards in `tests/test_scenarios.py` (cross-table bleed, fabricated consumer,
invented removal) all hold.

## Precision defects (true but low-information)

| ID | Observation | Example | Impact | Status |
|---|---|---|---|---|
| DEF-0007 | Module and file entities are reported as affected when the reachable
edge is an import or a schema declaration | `database-column-removed` reports
`app.services.orders` and `migrations/001_init.sql` | noise in short reports; a
reviewer must read the path to see the real consequence | OPEN |

Mitigation options (not yet implemented): exclude container kinds (`module`,
`repository`) from findings unless the change itself is a module-level change;
keep them available in the explanation but out of the headline list.

## Near-misses caught during development (fixed)

These were real false positives in earlier revisions, retained as regression
knowledge:

| Former behaviour | Consequence | Regression test |
|---|---|---|
| reverse path reconstruction followed `edge.src` instead of `edge.dst` | every finding had an empty/incorrect path | `test_impact.test_evidence_path_edges_exist_in_graph` |
| `self`/`cls` treated as ordinary locals | every method call on `self` was unresolved, hiding real edges (a false *negative*, but it also produced misleading unresolved records) | `test_resolution.test_inherited_method_resolves` |
| first-party missing imports treated as external | missing evidence silently became "external dependency" (false negative + false precision) | `test_resolution.test_missing_import_is_reported_not_guessed` |
| endpoint node identity included the source path | one endpoint split into two entities, so contract impact missed consumers | `test_contracts.test_endpoint_removed_is_breaking` |
| INSERT column ordering not preserved | wrote columns in the wrong order, attributing writes to the wrong column | `test_contracts.test_insert_writes_and_lists_columns` |
| config key namespace keyed by file+name | a renamed key looked like an unrelated addition | `test_scenarios.ScenarioFourConfig` |

## How a false positive is triaged

1. Reproduce with the scenario fixture or a minimal overlay.
2. Ask which rule authorises the finding (`finding.rule`).
3. Check every hop of the evidence path against the source; if a hop is not real,
   the defect is in extraction or resolution, not in the rule.
4. Fix the cause, add a regression test that fails before the fix, re-run the full
   suite, and record the entry here.

A finding is never removed by narrowing a test assertion.
