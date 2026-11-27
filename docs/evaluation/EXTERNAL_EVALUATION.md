# External Empirical Evaluation Report (B-07 Resolution)

This document records Butterfly's independent empirical evaluation over real
public open-source Python repositories cloned read-only under `.eval-corpus/`
(never executed, excluded from Git and packaging).

All Mission 2 self-hosting and synthetic corpus measurements
(`benchmarks/eval_corpus.py`, `docs/evaluation/ACCURACY_REPORT.md`) are
preserved untouched.

## 1. Frozen Corpus & Provenance

| Repository | URL | License | Pinned HEAD SHA | Role |
|---|---|---|---|---|
| `requests` | `https://github.com/psf/requests` | Apache-2.0 | `3c7baaa05ab4aa49cc819ce3a819d260de19c157` | Calibration (call sites & commits) |
| `click` | `https://github.com/pallets/click` | BSD-3-Clause | `08b803cf32ceb2ae6a772c62d5da42757a897d44` | Calibration (commits & full-repo) |
| `flask` | `https://github.com/pallets/flask` | BSD-3-Clause | `49943b5a94413a530761350f04e896f76e8d620e` | Locked Held-Out (call sites & commits) |
| `httpx` | `https://github.com/encode/httpx` | BSD-3-Clause | `e347fb5e93b91f7cf63a575f595f33db8d90fe20` | Split (`_api`/`_auth`/`_config` cal; `_urls`/`_client` held-out; commits split) |
| `fastapi` | `https://github.com/fastapi/fastapi` | MIT | `05e6df7e906c3decba377c37548019973f40bf15` | Locked Held-Out (commits & full-repo) |

Frozen SHA-256 ground-truth artifact digests verified by `benchmarks/eval_external.py`:

- `docs/evaluation/external_corpus_manifest.json`: `4a8f55527c07e568bb8b0e126bad88b84c38bde93b979bed7b16c3622b12b54b`
- `docs/evaluation/external_call_site_labels.json`: `6dab93482c7080c129a3c17f8e0fae1450504a92d1fc0d790ad940f39f732337`
- `docs/evaluation/external_change_scenarios.json`: `8e5c3647236bf366facf5cb558d250f07af26c11f8310a024a65815da0658906`

During pre-evaluation smoke indexing on `requests` (`requests/packages.py`), a
real `RecursionError` crash was discovered in `_resolve_scope_alias` when
indexing self-referential module assignments (`mod = mod.replace(...)`). That
generic cycle guard fix (`a70529e`) was committed prior to evaluation. Zero
rule tuning was performed against the locked held-out split.

## 2. Independent Call-Site Evaluation (320 Verified Sites)

Ground-truth labels were extracted independently from Python `ast` definitions,
imports, and class hierarchies without importing Butterfly. Dataset composition:
`calibration` = 130 sites (`requests`), `held_out` = 190 sites (`httpx` = 139,
`flask` = 51). Categories span `internal`, `external`, `builtin`, and explicit
`unresolved` negative examples (`getattr`, `setattr`, unannotated parameters,
dynamic callbacks).

| Split | n | TP | FP | FN | TN | Internal Precision | Internal Recall | Internal F1 | Exact Category/Target Acc | Candidate-Set Recall | Unresolved Over-claim FP |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `calibration` | 130 | 51 | 4 | 1 | 75 | `0.9273` | `0.9808` | `0.9533` | `0.9308` | `0.9808` | `3 / 26` |
| `held_out` | 190 | 79 | 0 | 1 | 110 | `1.0000` | `0.9875` | `0.9937` | `0.9158` | `0.9875` | `0 / 34` |
| `overall` | 320 | 130 | 4 | 2 | 185 | `0.9701` | `0.9848` | `0.9774` | `0.9219` | `0.9848` | `3 / 60` |

Repository-wide indexing observations:

- `requests`: `0.492s`, `36/36` Python files parsed (`0` parse errors), `call_resolution_rate = 0.3381`, `call_resolution_rate_internal = 0.8352`, `191` blocking unresolved records.
- `flask`: `0.759s`, `83/83` Python files parsed (`0` parse errors), `call_resolution_rate = 0.2811`, `call_resolution_rate_internal = 0.8391`, `269` blocking unresolved records.
- `httpx`: `0.677s`, `60/60` Python files parsed (`0` parse errors), `call_resolution_rate = 0.1508`, `call_resolution_rate_internal = 0.3551`, `1119` blocking unresolved records (`star_import`, `unresolved_attribute`).
- Unlabeled full-repo checks also parsed `click` (`91/91` files, `call_resolution_rate_internal = 0.9149`) and `fastapi` (`1233/1233` files, `call_resolution_rate_internal = 0.7456`, `0` parse errors).

Notes on calibration mismatches (`requests`):
- 3 calls in `src/requests/auth.py` (`r.close`, `r.register_hook` at lines 301/339/340) had parameter annotations (`r: Response`, `r: PreparedRequest`) inside inheritance/conditional imports that Butterfly validly inferred as `requests.models.Response.close` / `RequestHooksMixin.register_hook`; kept in frozen labels as conservative mismatches rather than altering ground truth post-run.
- 1 call (`_is_prepared` in `requests/cookies.py:46`) came from `if TYPE_CHECKING:` import alias `_types.is_prepared as _is_prepared`.

## 3. Historical Git-Commit Scenarios (52 Real Commits)

Evaluated across `base_sha..head_sha` using `engine.analyze_repository`:
- `calibration` (`n=24`: `click` 12, `requests` 8, `httpx` 4)
- `held_out` (`n=28`: `flask` 12, `fastapi` 10, `httpx` 6)

| Split | n | Semantic Accuracy | No-Op Clean | Changed-Symbol Recall | Negative-Guard FPs | Evidence-Path Validity | Mean Findings (Transitive vs Direct-Only) | Test Recall (Touched Tests) | Full-Suite Fallback | Mean Latency |
|---|---|---|---|---|---|---|---|---|---|---|
| `calibration` | 24 | `0.9583` | `1 / 2` | `0.9811` | `0` | `1.0000` | `46.25` vs `6.62` | `0.3421` | `1.0000` | `1.369s` |
| `held_out` | 28 | `1.0000` | `4 / 4` | `0.9934` | `0` | `1.0000` | `89.32` vs `25.68` | `0.2759` | `1.0000` | `2.424s` |
| `overall` | 52 | `0.9808` | `5 / 6` | `0.9902` | `0` | `1.0000` | `69.44` vs `16.88` | `0.3134` | `1.0000` | `1.937s` |

Key empirical takeaways:
1. Transitive consequence propagation finds `4.1x` more affected entities on average (`69.44` vs `16.88` direct-only depth<=1) while maintaining `0` negative-guard false positives across all `52` commits (`104` leaf guard checks) and `100.0%` non-root evidence path attachment.
2. Static test selection directly matches `31.34%` of touched pytest files because pytest test suites heavily invoke frameworks via fixtures, decorators, and test clients (`runner.invoke`, `client.get`) rather than direct symbol imports; Butterfly's uncertainty engine conservatively triggers `full_suite_required = True` (`100.0%`) whenever blocking dynamic constructs exist, preventing unsafe test skipping.
3. Forensic root cause of `noop=1/2` (`click-df7fe0b9`): although committed as a documentation/issue-reference cleanup (`expected_semantic_change: false`), `click-df7fe0b9` altered string literals inside `@pytest.mark.parametrize(..., pytest.param(..., id=...))` decorators in `tests/test_termui.py` and `tests/test_options.py`, modifying AST decorator constants (`decorators_changed` / `signature_changed`). Butterfly did not misfire on comments/docstrings (`requests-cd90742e` clean 0 changes); the frozen label is intentionally preserved untouched.
4. All measurements were run via `python benchmarks/eval_external.py`.

