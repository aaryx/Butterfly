# Defect register

Findings from implementation, self-review, adversarial testing and the security
pass. Every fixed defect lists the failing behaviour, the cause, and the regression
test that now guards it. `OPEN` items are known and disclosed; they are not
"wontfix" unless stated.

## Fixed during implementation and review

| ID | Severity | Component | Behaviour | Root cause | Regression test | Status |
|---|---|---|---|---|---|---|
| DEF-0001 | critical | impact | every finding had an empty/incorrect dependency path | reverse path reconstruction followed `edge.src` instead of `edge.dst` | `test_impact.test_evidence_path_edges_exist_in_graph` | FIXED |
| DEF-0002 | critical | resolution | `self.method()` never resolved; method edges missing everywhere | `self`/`cls` collected as ordinary locals and shadowed before the implicit-receiver rule | `test_resolution.test_inherited_method_resolves` | FIXED |
| DEF-0003 | high | resolution | a missing first-party module was treated as an external dependency | external fallback applied before first-party root check | `test_resolution.test_missing_import_is_reported_not_guessed` | FIXED |
| DEF-0004 | high | discovery | exclude rules matched path prefixes, silently excluding siblings (`app/services_extra` excluded by `app/services`) | prefix `startswith` instead of component comparison | `test_store.test_cache_clear_is_scoped`, `test_security.PathContainmentTests` | FIXED |
| DEF-0005 | medium | contracts | the same endpoint declared twice became two nodes, so contract impact missed one consumer | endpoint identity included the source path | `test_contracts.test_endpoint_removed_is_breaking` | FIXED |
| DEF-0006 | medium | contracts | `INSERT` column order was not preserved, mis-attributing writes | columns stored in a set | `test_contracts.test_insert_writes_and_lists_columns` | FIXED |
| DEF-0007 | low (precision) | impact | module/file container entities interleaved with callable findings in headline list | equal severity/sort rank with callables | `test_impact.test_container_findings_deprioritized_without_losing_evidence` + ADR `0006` (containers downgraded to `INFO` unless removed & sorted last while preserving evidence) | FIXED |
| DEF-0008 | high (usability) | policy | on a repository with any dynamic construct, `--strict` exits 4 for every change, including comment-only ones | blocking limitations were repository-wide, not change-scoped | `test_uncertainty_scope.py` (Cases A–F); `--scope change` evaluates change-relevant limitations while keeping global `status=PARTIAL` | FIXED (scoped mode) |
| DEF-0009 | medium | store | `cache clear` guard could be bypassed by a crafted path | guard relied on prefix comparison | `test_store.test_clear_refuses_outside_path` | FIXED |
| DEF-0010 | low | cli | `cache status` created the cache file it was reporting on | handler constructed the cache to read status | `test_cli.CacheCommands.test_cache_lifecycle` | FIXED |
| DEF-0011 | low | cli | `doctor` crashed with `AttributeError` (exit 3) instead of reporting | missing `--format` argument registration | `test_cli.BasicCommands.test_doctor` | FIXED |
| DEF-0012 | low | discovery | `.env` files were classified unsupported (dotfile has no extension) | extension-based detection only | `test_security.SecretHygieneTests.test_secret_values_never_appear_in_reports` | FIXED |
| DEF-0013 | medium | config | `"/etc"` and `C:foo` style roots passed the escape check on Windows | `os.path.isabs` alone does not reject drive-relative or POSIX-absolute strings on Windows | `test_security.PathContainmentTests.test_config_roots_cannot_escape` | FIXED |
| DEF-0014 | low | analysis hygiene | running analysis left untracked cache files in `git status` | no ignore file for the tool's own artefacts | `test_security.GitSafetyTests.test_analysis_does_not_touch_git_state` | FIXED |
| DEF-0015 | low | uncertainty | instance-attribute calls were counted as blocking unresolved references | category derivation used `reason` only, defaulting to `unresolved_call` | `test_security`, `test_resolution` | FIXED |
| DEF-0016 | medium | reporting | declared column nodes carried no source location, so evidence could not cite the schema | node created without a location | `test_contracts.test_create_table_columns_and_nullability` | FIXED |
| DEF-0019 | low | distribution | no SBOM shipped for the package | no SBOM generated | `docs/sbom.cdx.json` (CycloneDX 1.5 JSON) | FIXED |
| DEF-0020 | medium | test quality | no mutation testing executed | no mutation harness implemented | `benchmarks/mutate.py` (19/20 = 95.0% killed) | FIXED |
| DEF-0021 | low | reporting | human summary printed `Unresolved (blocking) 0` while status was `PARTIAL` | omitted limitation codes and total blocking count | `report.py` prints `Blocking limitations N (codes...)`; verified against fixture | FIXED |
| DEF-0022 | high | resolution | dynamic framework call (`requests.post(f"{BASE_URL}/...")`) incremented `call_edges` alongside `unresolved` | `_handle_framework_call` returned boolean `True` for both resolved and blocking unresolved | `test_resolution.test_dynamic_framework_call_is_not_counted_as_resolved_call_edge` | FIXED |
| DEF-0023 | high | resolution | OpenAPI-declared operations without Python route decorators failed to match `requests.*` consumers | `_apply_openapi()` ran after `_resolve_calls()` in `_Builder.build()` | `test_resolution.test_openapi_only_endpoint_links_consumer_before_call_resolution` | FIXED |
| DEF-0024 | critical | resolution | relative `from . import submodule` treated as top-level external import (`import submodule`) | `_resolve_imports` checked `import_fact.module is None` without `level == 0` | `test_resolution.test_from_dot_import_submodule_resolves` | FIXED |
| DEF-0025 | critical | store | warm cache hits dropped Phase 2 `all_exports`, `scope_bindings`, `class_attributes`, and `router_prefixes` | `facts_from_dict` did not deserialize the 4 added `FileFacts` fields | `test_store.test_cached_facts_preserve_scope_bindings_class_attrs_router_prefixes_and_all_exports` | FIXED |
| DEF-0026 | medium | security / report | markdown limitation message and human evidence location path were not sanitized for ANSI/bidi/C1 controls | `sanitize()` lacked C1/bidi/newline stripping and two call sites bypassed `sanitize()` | `test_security.test_terminal_bidi_ansi_and_newline_sanitized_across_reports` | FIXED |
| DEF-0027 | medium | discovery | root-anchored `.gitignore` rules (`/foo`) never matched repository-relative paths | `add_file()` passed filesystem `root_abs` as prefix instead of `rel_base=""` | `test_discovery_git_engine.test_anchored_gitignore_negation_and_exclude_prefixes` | FIXED |
| DEF-0028 | medium | performance | `_candidates()` performed linear `O(|nodes|)` scan per unresolved lookup | scanned `self._by_qualname` on every lookup | `butterfly/resolve.py` `_by_short_name` index (68-file self-host build 12.510s profiled -> 4.375s) | FIXED |
| DEF-0029 | critical | resolution | mutual/cyclic alias bindings triggered `RecursionError` on real open-source repos (`psf/requests` `requests/packages.py`) | `_resolve_scope_alias` lacked visited cycle guard | `test_resolution.test_self_referential_module_and_local_aliases_do_not_recurse` (`_active_aliases` guard) | FIXED |
| DEF-0030 | high | contracts | `ALTER TABLE ... DROP COLUMN` returned `kind="drop_column"`, breaking `SqlStatement.kind == "alter_table"` API contract | separate `kind` value emitted instead of handling empty `create_columns` with `"DROP"` in `track_migration_sequence` | `test_contracts.SqlTests.test_alter_table_drop_column` | FIXED |
| DEF-0031 | high | cross-language | OpenAPI diffs under `.butterfly/services.json` produced unscoped `entity_removed` instead of `contract_changed` on `svc::METHOD /path` | `contract_changes()` ignored service boundary prefix and `services` was omitted in `index_repository` / `simulate_*` | `test_polyglot_lab.test_cross_language_signature_auth_sql_openapi_and_slice` | FIXED |
| DEF-0032 | medium | ts-adapter | exported `test*` functions in `.test.ts` files stayed `kind="function"`, omitting them from `butterfly tests` selection | `tsadapter` only tagged callback `test(...)` calls, not `is_test_file` `test*` function decls | `test_polyglot_lab.test_cross_language_signature_auth_sql_openapi_and_slice` | FIXED |
| DEF-0033 | high | behavior | hostile deeply nested Python expressions (`(` * 220) triggered uncaught `MemoryError` from `ast.parse` during fuzzing (`iter=275`) | `classify_python_behavior` only caught `SyntaxError`, not `(RecursionError, MemoryError, ValueError)` | `test_behavioral_and_contracts.test_hostile_deep_python_and_ts_text_slice_classifier` + `benchmarks/fuzz.py` | FIXED |
| DEF-0034 | high | packaging / ts-adapter | wheel-installed CLI outside checkout failed to load `typescript` inside `_ts_extractor.cjs` even when `BUTTERFLY_TS_BACKEND` was configured | `_ts_extractor.cjs` `loadTs()` only checked relative `..` / local `node_modules` and `tsadapter.py` did not forward `BUTTERFLY_TS_PACKAGE_DIR` | `test_packaging.test_wheel_build_and_isolated_outside_checkout_execution` (`backend doctor typescript` + outside-checkout TS analysis) | FIXED |
| DEF-0035 | high | ts-adapter | TypeScript/JS files binding local identifiers named `constructor`, `toString`, or `valueOf` crashed `_ts_extractor.cjs` (`assignments[name].push is not a function`) discovered on `colinhacks/zod` | plain `{}` object lookup in `collectScopeBindings` collided with `Object.prototype` properties | `test_typescript.test_prototype_key_identifiers_do_not_crash_ts_extractor` (`Object.create(null)` + `hasOwnProperty`) | FIXED |
| DEF-0036 | high | ts-adapter / store | `_extract_ts_js()` bypassed `FactCache`, forcing full Node subprocess re-extraction of every unchanged TS/JS file on cached or multi-commit runs | `_Builder._extract_ts_js` did not consult `fact_provider.cache`, whereas `_extract_python` cached per-file facts | `test_typescript.test_cross_file_ts_impact_and_test_selection` (verifies cache population, identical cached output, and file-tree digest invalidation) | FIXED |

## Resolved infrastructure items (formerly OPEN)

### DEF-0007 — module-level consequences (resolved per ADR 0006)
Container kinds (`NodeKind.MODULE`, `NodeKind.REPOSITORY`) now receive `Severity.INFO` unless removed directly and sort strictly behind concrete callable/contract/schema/workflow findings while preserving all `IMPORTS` provenance.

### DEF-0017 — stdlib trace measurement & branch coverage (`coverage 7.17.5`)
`benchmarks/coverage.py` reloads `butterfly` inside `trace` so `__init__.py` top-levels are attributed, while `.venv` dev-only `coverage --branch` provides true statement + branch measurement across all modules (`__main__.py` stays omitted as subprocess wrapper).

### DEF-0018 — GitHub Actions SHA pinning
All `uses:` references in `.github/workflows/ci.yml` and `.github/workflows/butterfly-pr.yml` are now pinned to verified 40-character commit SHAs (`actions/checkout@11d5960a326750d5838078e36cf38b85af677262`, `actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065`, `actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02`).

## How defects are recorded

Severity: `critical` (wrong result that a user would act on), `high` (missing
evidence or a broken safety property), `medium` (wrong in a narrow case), `low`
(quality, usability, measurement). Every fixed entry names a test that fails
without the fix.
