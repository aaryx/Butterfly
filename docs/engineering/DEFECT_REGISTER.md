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
| DEF-0007 | low (precision) | impact | module/file entities reported as affected consequences | they are reachable through real import/declaration edges | none yet (see mitigation) | OPEN |
| DEF-0008 | high (usability) | policy | on a repository with any dynamic construct, `--strict` exits 4 for every change, including comment-only ones | blocking limitations are repository-wide, not change-scoped | `test_scenarios.ScenarioFiveDynamic` asserts the intended behaviour | OPEN (by design, needs an escape hatch) |
| DEF-0009 | medium | store | `cache clear` guard could be bypassed by a crafted path | guard relied on prefix comparison | `test_store.test_clear_refuses_outside_path` | FIXED |
| DEF-0010 | low | cli | `cache status` created the cache file it was reporting on | handler constructed the cache to read status | `test_cli.CacheCommands.test_cache_lifecycle` | FIXED |
| DEF-0011 | low | cli | `doctor` crashed with `AttributeError` (exit 3) instead of reporting | missing `--format` argument registration | `test_cli.BasicCommands.test_doctor` | FIXED |
| DEF-0012 | low | discovery | `.env` files were classified unsupported (dotfile has no extension) | extension-based detection only | `test_security.SecretHygieneTests.test_secret_values_never_appear_in_reports` | FIXED |
| DEF-0013 | medium | config | `"/etc"` and `C:foo` style roots passed the escape check on Windows | `os.path.isabs` alone does not reject drive-relative or POSIX-absolute strings on Windows | `test_security.PathContainmentTests.test_config_roots_cannot_escape` | FIXED |
| DEF-0014 | low | analysis hygiene | running analysis left untracked cache files in `git status` | no ignore file for the tool's own artefacts | `test_security.GitSafetyTests.test_analysis_does_not_touch_git_state` | FIXED |
| DEF-0015 | low | uncertainty | instance-attribute calls were counted as blocking unresolved references | category derivation used `reason` only, defaulting to `unresolved_call` | `test_security`, `test_resolution` | FIXED |
| DEF-0016 | medium | reporting | declared column nodes carried no source location, so evidence could not cite the schema | node created without a location | `test_contracts.test_create_table_columns_and_nullability` | FIXED |

## Open items

### DEF-0007 — module-level consequences (precision)
Affected: `impact.py`. A module or file node can be reached through an import or a
declaration edge and is then reported like any other consequence. The path is real,
so this is not a false positive, but it dilutes the headline list.
Mitigation options: filter container kinds from the headline (keep in the
explanation), or downgrade their severity to `info`. Not implemented because it
needs a product decision about what a "module is affected" means.

### DEF-0008 — repository-wide blocking limitations
Affected: `uncertainty.py`, `policy.py`. A single unavoidable dynamic construct
makes every analysis `PARTIAL`, which with `--strict` blocks every merge. This is
correct by the stated contract and hostile in practice. Options: allow-listing
specific unresolved records with a justification and an expiry, per-category
`unknown_handling`, or scoping limitations to the change set. Each changes the
contract, so none was implemented unilaterally.

### DEF-0017 — `util.py` statement coverage measured as 0%
Affected: `benchmarks/coverage.py`. The harness reports 0% for `util.py` and
`__main__.py` even though their functions are exercised; `trace` does not attribute
module-level code of some imported modules, and `__main__` runs in a subprocess.
Reported as measured rather than adjusted; the overall figure is therefore a
lower bound.

### DEF-0018 — GitHub Actions are tag-pinned, not SHA-pinned
Affected: `.github/workflows/*.yml`. SHA pinning is the recommended hardening;
tags are used here with an explicit comment and a tracked item. A compromised tag
would affect CI only (read-only permissions, no secrets).

### DEF-0019 — no SBOM, no signed artefacts
Affected: distribution. Zero runtime dependencies keeps the surface small, but a
release should still ship an SBOM and provenance. Not implemented.

### DEF-0021 — human summary does not show blocking limitation counts
Affected: `report.py`. The human header prints `Unresolved (blocking) 0` while the
analysis status is `PARTIAL`, because the line counts blocking *unresolved records*
and the status also derives from `DYNAMIC_CONSTRUCTS`. A reviewer reading only the
header can be surprised by `PARTIAL`. Observed in the verified README quick start.
Fix: rename the line to `Blocking limitations N` and add the limitation codes.

### DEF-0020 — no mutation testing executed
Affected: test quality evidence. No mutation tool is installed and none was
written in this run. Critical logic is covered by targeted tests and reviewed
manually (`RELEASE_GATES.md` records the gate as NOT_EXECUTED, not passed).

## How defects are recorded

Severity: `critical` (wrong result that a user would act on), `high` (missing
evidence or a broken safety property), `medium` (wrong in a narrow case), `low`
(quality, usability, measurement). Every fixed entry names a test that fails
without the fix.
