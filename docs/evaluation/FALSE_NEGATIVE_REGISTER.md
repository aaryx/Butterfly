# False negative register

A false negative is a real consequence that the analysis fails to report *and does
not declare as unknown*. Missing a consequence while declaring `PARTIAL` is a
documented limitation; missing it while claiming `COMPLETE` is a defect.

## Confirmed false negatives

| ID | Scenario | Missed consequence | Declared unknown? | Status |
|---|---|---|---|---|
| — | — | none in the labelled scenarios | — | — |

All asserted ground-truth consequences are reported in the seven scenarios
(`docs/evaluation/ACCURACY_REPORT.md`).

## Structural gaps: consequences Butterfly cannot see

Each gap below is *declared* by an unresolved record or a limitation code, so it
is a limitation rather than a silent false negative. They are still risks: a
reviewer who ignores the `PARTIAL` status is relying on an incomplete answer.

| ID | Gap | Category reported | Affected change types |
|---|---|---|---|
| FN-01 | Call on a value of unknown type (`obj.method()` where `obj` is a parameter/local) | `local_binding` (informational, non-blocking) | any |
| FN-02 | Call on an instance attribute (`self.cache.get()`) | `instance_attribute` (informational) | any |
| FN-03 | Dynamic dispatch via `getattr`/`importlib`/plugin registry | `dynamic_dispatch`, `dynamic_import` (blocking) | any |
| FN-04 | SQL built by concatenation or f-string | `dynamic_sql` (blocking) | schema changes |
| FN-05 | HTTP call with a computed URL | `dynamic_api_consumer` (blocking) | API contract changes |
| FN-06 | Configuration key provided only at runtime (no declaration, no read) | none — invisible | config changes |
| FN-07 | Consumer in a different repository/service | out of scope, stated in README | API/event changes |
| FN-08 | Behavioural regression caused by a body change in a dynamically-called function | `body_changed` low severity; no call path | any |
| FN-09 | Non-Python code (JS client, Go worker) consuming the same API | `UNSUPPORTED_LANGUAGES` (blocking) | any contract change |
| FN-10 | Tests that would fail for reasons unrelated to static dependency (flaky, shared state) | none; the plan says unselected tests are not proven safe | any |
| FN-11 | Ternary receiver (`FastClient() if flag else SlowClient()`) | `local_binding` (informational) | call dispatch |
| FN-12 | Chained constructor/method calls (`Runner().execute()`) | constructor `calls` only; chained method unextracted (`_expr_parts`) | method signature change |
| FN-13 | Event publisher edit propagating forward across `Event` to subscriber | publisher signature/body does not follow `subscribes` in reverse traversal | event contracts |
| FN-14 | Module-level constant instantiations (`settings = Settings()`) | `defines` on module constant rather than module `calls` edge | class `__init__` changes |

FN-01/FN-02 are the largest measured gaps: 14 of 42 call sites in the acceptance
fixture are local-receiver calls. They are informational because a method on an
untracked value is usually a library object (list, dict, response), not a
repository dependency — but "usually" is not "always", and a service object passed
as a parameter would be missed. Raising this requires type inference from
annotations (roadmap 0.2).

FN-09 is the reason `--strict` exits 4 on the fixture: a repository with any
JavaScript consumer cannot be certified by a Python-only analyser.

## Near-misses found and fixed

| Former behaviour | Consequence | Regression test |
|---|---|---|
| first-party module missing from the snapshot treated as external | real consumers behind a missing file silently disappeared | `test_resolution.test_missing_import_is_reported_not_guessed` |
| path-prefix exclusion matched `app/services` inside `app/services_extra` | whole directories silently excluded from analysis | `test_security.PathContainmentTests`, `test_store.test_cache_clear_is_scoped` |
| `self` shadowed by local-name collection | every `self.method()` call unresolved | `test_resolution.test_inherited_method_resolves` |
| removed symbol's dependents looked up only in the new graph | deletions reported no dependents at all | `test_semdiff.test_removed_function_is_reported_from_old_side`, `test_scenarios.ScenarioOneSignature` |
| declared column nodes had no location | evidence path could not cite the schema declaration | `test_contracts.test_alter_table_drop_column` |

## Protocol

1. A missed consequence is first classified: *declared* (an unresolved record
   exists) or *silent*.
2. Silent misses are critical defects; they block the release gate for the
   affected change category.
3. Declared misses are recorded here with the category a user would see, so the
   limitation is discoverable from the product, not only from the source.
4. Every confirmed critical false negative gets a fixture that reproduces it before
   the fix, and the fixture stays in the suite.
