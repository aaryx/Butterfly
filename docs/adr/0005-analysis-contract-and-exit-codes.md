# ADR 0005 — Explicit analysis status, separate policy verdict, five exit codes

- **Status:** Accepted
- **Date:** 2026-11-27

## Context

A change-analysis tool in CI has one job it must never fail at: it must not report
success when it could not see. Two conventions in the ecosystem are insufficient:

- "exit 0 = analysed fine" hides the difference between *found nothing* and
  *could not look*;
- folding uncertainty into a finding's severity makes "unknown" indistinguishable
  from "low".

The mission requires: "No unresolved dependency is silently converted into a
confirmed safe result", "Strict mode cannot pass silently after incomplete
analysis", and it proposes an exit-code contract.

## Decision

1. Every analysis has an explicit **status**: `COMPLETE` or `PARTIAL`. `PARTIAL`
   is forced by any blocking limitation (unsupported code files, blocking
   unresolved references, dynamic constructs, parse errors, truncation).
2. Findings and **policy verdicts are separate objects**. A finding says what
   could happen; a policy rule says what the repository requires. A `PASS` is
   defined as "configured requirements satisfied" and every report says so.
3. Policy verdicts are `PASS` / `WARN` / `FAIL` / `UNKNOWN`, with
   `unknown_handling` (`pass` | `warn` | `fail`) deciding how `UNKNOWN` affects the
   process. `--strict` and `--require-complete` force `UNKNOWN` to be blocking.
4. Exit codes: `0` success/policy satisfied, `1` policy violation, `2` invalid
   invocation or configuration, `3` internal/operational failure, `4` incomplete
   analysis preventing a required decision. Documented in
   `docs/CLI_SPECIFICATION.md` and asserted in `tests/test_cli.py`.

## Consequences

- CI authors can distinguish "merge is fine", "merge is blocked by policy",
  "Butterfly is misconfigured" and "Butterfly could not see enough to decide".
- A partial analysis on a strict pipeline fails loudly; the fixture
  `dynamic-plugin` demonstrates this (`tests/test_cli.py::DynamicScenarioExitCodes`).
- Every blocking limitation must be classified deliberately; there is no bucket of
  "warnings" that disappears.
- Some users will see exit 4 where other tools would exit 0. That is the intended
  behaviour and is documented in the README's limitations section.

## Alternatives considered

| Alternative | Why rejected |
|---|---|
| 0/1 only (pass/fail) | cannot express "could not analyse"; forces a lie in one direction |
| Single score with a threshold | not explainable, not stable, hides the reason |
| Exit 4 by default without `--strict` | would make the default experience hostile to gradual adoption; opt-in is documented |
