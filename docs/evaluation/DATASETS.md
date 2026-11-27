# Datasets

## 1. `fixtures/butterfly-commerce-lab` (development fixture)

A synthetic but realistic Python service repository used by nearly every test.

| Property | Value |
|---|---|
| Analysed files | 21 (19 Python, 1 SQL migration, 1 OpenAPI JSON) |
| Graph | 96 nodes / 154 edges |
| Endpoints | 5 declarations, 3 unique after deduplication |
| Tables / columns | 3 / 11 |
| Events | 2 (`order.created`, `payment.processed`) |
| Configuration keys | 4 declared |
| Tests | 5 |
| Declared workflows | 2 (`checkout` critical, `payment-settlement` high) |
| Known dynamic constructs | 1 dynamic SQL statement, 1 dynamic API consumer |
| Baseline analysis status | `PARTIAL` (because of the two constructs above) |
| Baseline resolution | 42 call sites → 26 edges (61.9%); 74.3% excluding local receivers |

Layout: `app/api.py` (routes), `app/http.py`, `app/config.py` (`Settings`), `app/db.py`,
`app/events.py` (`EventBus`), `app/models.py`, `app/services/{payments,orders,inventory}.py`,
`app/workers/payment_worker.py`, `app/clients/checkout_client.py`,
`migrations/001_init.sql`, `openapi.json`, `tests/`, `.butterfly/workflows.json`.

Every scenario in `fixtures/scenarios/*` is an overlay applied on top of this
repository as a second commit.

**Bias disclosure:** the fixture was written together with the analyser. It tests
whether documented rules are implemented, not whether the rules match reality.

## 2. `fixtures/scenarios/*` (acceptance scenarios)

| Directory | Overlay content |
|---|---|
| `signature-change` | `process_payment` loses a required parameter |
| `api-response-field-removed` | OpenAPI + handler drop `currency` from the response |
| `database-column-removed` | migration/writer drop `orders.currency` |
| `config-key-rename` | `CHECKOUT_CURRENCY` → `CHECKOUT_CURRENCY_CODE` |
| `dynamic-plugin` | plugin loaded via `importlib`/`getattr`, dispatch by string |
| `formatting-only` | comments, blank lines, quote style |
| `dependency-cycle` | mutual import between services + new function |

Each overlays files via `overlay/` and removes files listed in `DELETE`.

## 3. Synthetic graphs (algorithm and performance tests)

Deterministic generators in `benchmarks/bench.py` (`chain`, `fanout`, `cycle`,
`sparse`, `dense`) at 1 000 / 10 000 / 100 000 nodes, plus random graphs generated
with fixed seeds in `tests/test_graph_algorithms.py` and
`tests/test_properties.py` (seeds are printed in assertion messages so a failure is
reproducible).

## 4. Adversarial fixtures (security and robustness)

Constructed inline in `tests/test_security.py`:

| Fixture | Purpose |
|---|---|
| module with import-time sentinel write | proves analysis never executes repository code |
| `.env` with a secret literal | proves values never reach a report |
| config with absolute / `..` roots | proves containment |
| symlink pointing outside the root | proves escape refusal (skipped where the OS forbids symlink creation) |
| non-UTF-8 file, unicode paths, CRLF file, 100 MB-class file name | decoding and path handling |
| file-count limit exceeded | truncation reporting |
| corrupt SQLite cache | rebuild path |
| malformed patch, patch outside the file | simulation safety |
| malicious policy and config JSON | validation |

## 5. Phase 4 Evaluation Corpus (`docs/evaluation/corpus_manifest.json`)

- **`docs/evaluation/call_site_labels.json`**: 247 independently AST-verified
  call sites spanning `fixtures/butterfly-commerce-lab` (47 calibration sites),
  `butterfly/{graph,impact,semdiff,report}.py` (100 calibration sites), and
  `butterfly/{engine,policy,uncertainty,store,contracts}.py` (100 held-out
  sites). Labels distinguish internal symbols/typed parameters vs builtins,
  external modules, and untracked local receivers without invoking Butterfly.
- **`benchmarks/eval_corpus.py`**: 32 Git-commit change scenarios (16 calibration,
  16 held-out including 3 real deltas over copies of `butterfly/*.py`).
- **External public repositories (`flask`, `click`, `requests`, `httpx`,
  `fastapi`)**: explicitly recorded as `BLOCKED` (network download not
  authorized in this session).
- **Historical bug-fix commit execution / runtime coverage data**: out of scope
  because Butterfly never executes analyzed repository code.

## 6. Dataset hygiene rules

1. No dataset may be produced by Butterfly itself.
2. Test expectations are written before the measurement and committed with the
   fixture.
3. Unknown/unsupported cases are kept in the dataset and reported; they are never
   dropped to improve a headline metric.
4. Any future real-world corpus must be pinned by commit, stored as a manifest of
   paths and hashes (not vendored source), and separated into development and
   held-out splits before any tuning.
