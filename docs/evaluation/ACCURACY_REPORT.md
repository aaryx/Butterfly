# Accuracy report

Scope: **labelled fixtures only**. No claim in this document applies to arbitrary
repositories. Produced from a direct analysis run on 2026-11-27 with
`mode="base-head", base="HEAD~1", head="HEAD"`, `use_cache=False`, on Windows 11 /
CPython 3.14.3.

## 1. Summary

| Measure | Value |
|---|---|
| Automated tests | 165 run, 165 passed, 0 failed, 1 skipped (symlink privilege) |
| Assertions in the acceptance scenarios (`tests/test_scenarios.py`) | 24, all satisfied |
| Scenario consequences inspected | 7 scenarios, 31 reported consequences |
| Confirmed false positives in scenarios | 0 |
| Confirmed false negatives in ground-truth sets | 0 |
| Analyses with `COMPLETE` status | 0 of 7 (all `PARTIAL`, see §5) |
| Oracle agreement (graph algorithms) | exact, on all random graphs tested |

## 2. Per-scenario results

Reported sets are reproduced verbatim so a reader can audit them. "Expected"
means asserted by the pre-written tests; entities beyond that are listed as
*additional* and judged below.

### 2.1 `signature-change` — required parameter removed
- Status `PARTIAL` (fixture baseline), policy `WARN`, 7 findings.
- Changes: `signature_changed` + `body_changed` on
  `app.services.payments.process_payment`.
- Affected: `app.services.orders.create_order`, `app.api.checkout`,
  workflows `checkout` and `payment-settlement`,
  tests `test_process_payment_records_amount`,
  `test_process_payment_rejects_non_positive_amount`,
  `test_create_order_returns_identifier`.
- Expected: callers, endpoint handler, workflow, tests — all present.
- Additional: the second workflow (`payment-settlement`) is defensible: its member
  list includes `process_payment`, so it is genuinely reachable.
- False positives: none.

### 2.2 `api-response-field-removed` — response field dropped
- Status `PARTIAL`, policy `FAIL` (`API-001`), 4 findings.
- Changes: `contract_changed` on `POST /checkout` (`response_field_removed`).
- Affected: `app.api.checkout`, `app.clients.checkout_client.submit_checkout`,
  workflow `checkout`.
- Expected: contract break, known consumer linked, dynamic consumer **not**
  linked — all satisfied (`submit_checkout_dynamic` absent,
  `dynamic_api_consumer` present as blocking unresolved).
- Precision note: the known consumer finding is `potential_consequence` with
  `inferred` resolution (URL literal matching), correctly not claimed as confirmed.

### 2.3 `database-column-removed` — column dropped
- Status `PARTIAL`, policy `WARN`, 8 findings.
- Changes: `schema_object_removed` (`orders.currency`), `edge_removed` on
  `fetch_order`.
- Affected: `app.services.orders.fetch_order`, `create_order`,
  module `app.services.orders`, `migrations/001_init.sql`,
  module `tests.test_orders`, and two tests.
- Expected: readers/writers of the column and their tests — satisfied.
  Cross-table guard (`process_payment`) — satisfied (absent).
- **Precision observation:** module-level entities (`app.services.orders`,
  `tests.test_orders`) and the migration file are reported. They are reachable via
  real edges, but a module/file is low-information as a "consequence". This is
  recorded as a precision defect (DEF-0007), not counted as a false positive
  because the relationship is real.

### 2.4 `config-key-rename` — configuration key renamed
- Status `PARTIAL`, policy `WARN`, 10 findings.
- Changes: `config_declaration_removed` (`CHECKOUT_CURRENCY`),
  `entity_added` (`CHECKOUT_CURRENCY_CODE`), plus three `body_changed` and two
  `edge_removed` records from the edited modules.
- Affected: `app.services.orders.fetch_order` (the stale reader),
  `create_order`, `app.api.checkout`, workflow `checkout`, two tests.
- Expected: stale reader found, rename surfaced as an addition — satisfied.
- Note: the declaration is removed while references remain, which is exactly the
  distinction the model was redesigned to express.

### 2.5 `dynamic-plugin` — dynamic dispatch introduced
- Status `PARTIAL`, policy `WARN` (default) / exit 4 with `--strict`, 1 finding.
- Blocking categories: `dynamic_import`, `dynamic_dispatch` (plus the baseline
  `dynamic_sql`, `dynamic_api_consumer`).
- Expected: explicit uncertainty and no fabricated consumer — satisfied
  (`app.services.inventory.reserve` absent from findings).

### 2.6 `formatting-only` — comments and whitespace
- Status `PARTIAL` (baseline), policy `WARN`, **0 findings**, 0 semantic changes.
- File changes present and marked `semantic: false`, with the note that all
  textual changes are semantically neutral.
- Expected: no invented behavioural regression — satisfied exactly.

### 2.7 `dependency-cycle` — import cycle introduced
- Status `PARTIAL`, 1 finding, graph `has_cycle: true`.
- Two consecutive runs produce identical finding ids and order.
- Expected: termination and determinism — satisfied.

## 3. Graph algorithm agreement

`tests/test_graph_algorithms.py::OracleTests.test_random_graphs_match_oracle` and
`test_forward_traversal_matches_reverse_on_inverted_graph` compare the engine against an
independent implementation (`graph.reachable`) on random graphs (fixed seeds,
sizes up to 200 nodes, edge densities 1–4 per node, including cycles). Result:
**exact agreement on all runs**, including budget-truncation cases where both must
report the same truncation flag.

## 4. Evidence quality

| Property | Result |
|---|---|
| Every finding has a non-empty path | yes (asserted) |
| Every path hop exists as a real edge with the recorded kind | yes (asserted) |
| Every hop has a source location | yes, except workflow declarations (line 0) |
| Stable ids across runs | yes (byte-identical JSON asserted) |
| Findings without evidence but with explicit unknown reason | counted separately and allowed by design |

## 5. Unknown rate

Every scenario is `PARTIAL` because the base fixture contains one dynamic SQL
statement and one dynamic API consumer. That is a property of the repository, not
of the change, and it has a sharp product consequence:

> On this fixture, `butterfly check --strict` exits 4 for **every** change,
> including `formatting-only`.

That is the designed behaviour (incomplete analysis must not pass a strict gate),
and it is also a usability problem for real repositories with a few unavoidable
dynamic constructs. It is recorded as DEF-0008 with the mitigation options
(per-category `unknown_handling`, allow-listing specific unresolved records with
justification, or a `--blocking-categories` filter). Until one is implemented, the
honest recommendation is: use `--strict` only where the repository has no known
dynamic constructs, or accept exit 4 as "review required".

## 6. What this report does not establish

- Any precision or recall figure for real repositories.
- That severity, workflow criticality or test selection correlate with real
  failures.
- That the resolution rules generalise beyond Python patterns in the fixture.

The mission's suggested goal of ≥90% precision and recall for labelled fixtures is
met *only* in the sense that all asserted expectations pass; the sample is 7
scenarios and 31 consequences, and the fixture was co-designed with the analyser.
That is disclosed rather than presented as a 90% accuracy claim.
