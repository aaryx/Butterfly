# Policy rules

Policy is a separate layer from analysis. Analysis says what could happen; policy
says what this repository requires a human or CI to do about it. A `PASS` means
"the configured rules were satisfied", never "the change is safe".

## Verdicts

| Verdict | Meaning | Exit code (`check`) |
|---|---|---|
| `PASS` | every configured rule was satisfied | 0 |
| `WARN` | a rule produced a non-blocking warning | 0 |
| `FAIL` | a rule with verdict `fail` triggered | 1 |
| `UNKNOWN` | required analysis was incomplete, or a rule is `unknown` | 4 with `--strict` or `--require-complete`, else 0 |

`ignore` disables a rule's contribution. `unknown_handling` (top-level) defines
what an `UNKNOWN` verdict does to the exit code: `pass` (0), `warn` (0 with a
warning) or `fail` (4). The default is `warn`, and `--strict` overrides it to
`fail` for that invocation.

## Rule types

### `breaking_contract_change`
Triggers when any change in the set is a breaking contract change: removed
endpoint, removed response field, newly required request field, removed column,
removed/renamed configuration declaration. Default verdict `fail`.

Parameters: none. The analysis decides what is breaking; the rule does not
re-derive it.

### `critical_workflow_affected`
Triggers when a declared workflow with `criticality >= minimum_criticality`
(default `high`) contains an affected entity. Default verdict `warn`.

The rule reports the workflow id, its criticality and the affected member. It
does not claim the workflow breaks — only that a declared member is reachable from
the change.

### `incomplete_analysis`
Triggers when status is `PARTIAL` (or `limitations.scope.change_status == "PARTIAL"` when `scope = "change"`), reporting the blocking limitation codes.
Default verdict `unknown`.

When `scope = "change"`, unrelated repository-wide unknowns excluded with explicit rule and evidence do not fail strict evaluation of `change_status`, while global `status` remains `PARTIAL` and `PASS` carries an explicit note that change-scoped `PASS` is not proof of repository-wide safety.

This is the rule that makes "silent safety" impossible: with
`unknown_handling = fail` (or `--strict`), a partial analysis (in the active scope) cannot exit 0.

### `unresolved_blocking_references`
Triggers when blocking unresolved references remain. Default verdict `warn`;
parameters: `min_count` (default 1).

### `missing_test_evidence`
Triggers when a finding with severity `high` (parameterisable, default `high`) has
no selected test in the test plan. Default verdict `warn`.

The rule states what is missing; it never asserts the change is untested.

### `max_affected_entities`
Triggers when the number of affected entities exceeds `max_entities` (default
200). This is a review-scope guard: a change that reaches this many entities
deserves a different review process, not a claim of danger.

## File format

`.butterfly/policy.json`:

```json
{
  "schema_version": 1,
  "unknown_handling": "warn",
  "rules": [
    {"id": "API-001", "type": "breaking_contract_change", "verdict": "fail",
     "description": "Fail on a detected breaking API contract change."},
    {"id": "WF-001", "type": "critical_workflow_affected", "verdict": "fail",
     "params": {"minimum_criticality": "critical"}}
  ]
}
```

Validation is strict: unknown top-level keys, unknown rule keys, unknown rule
types, unknown verdicts, missing ids and non-numeric parameters are rejected with
`ConfigError` (exit 2) and a message naming the offending field. A policy that
cannot be understood never silently degrades to a permissive default.

`policy_id` is the digest of the effective policy (including defaults), so a
verdict in a log can be tied to the exact rule set that produced it.

## Determinism

Rules are evaluated in declaration order, results keep that order, and
`triggered` is sorted by rule id. Two runs over identical input produce identical
policy documents.

## What policy deliberately cannot do

- Suppress a finding from the analysis.
- Turn `PARTIAL` into `COMPLETE`.
- Grant a pass when the analysis did not run.
- Express a rule the analysis cannot evaluate (no regex over source text, no
  custom scripts in 0.1).

## Defaults

The defaults shipped by `butterfly init` are exactly `DEFAULT_POLICY` in
`butterfly/policy.py`:

| id | type | verdict |
|---|---|---|
| API-001 | breaking_contract_change | fail |
| WF-001 | critical_workflow_affected (>= high) | warn |
| UNC-001 | incomplete_analysis | unknown |
| UNC-002 | unresolved_blocking_references | warn |
| TEST-001 | missing_test_evidence (>= high) | warn |
| SCALE-001 | max_affected_entities (> 200) | warn |

## Recommended CI presets

| Preset | Change |
|---|---|
| Advisory | `unknown_handling: warn`, all rules `warn` |
| Review gate | defaults |
| Merge gate | defaults + `WF-001: fail` + `--strict` |
| Strict release branch | merge gate + `TEST-001: fail` + `SCALE-001: fail` |
