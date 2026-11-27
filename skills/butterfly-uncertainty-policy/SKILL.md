---
name: butterfly-uncertainty-policy
description: Preserve Butterfly's honesty contract — unresolved references stay unresolved, PARTIAL never passes a strict gate, policy verdicts stay separate from findings, and exit codes stay stable — when changing uncertainty.py, policy.py, cli.py or config.py.
---

# Butterfly uncertainty and policy

## Purpose

The product's central promise is that it never converts "I could not see" into
"safe". This skill protects that promise when changing uncertainty accounting,
policy evaluation or the CLI exit-code mapping.

## Activation conditions

Load when changing:

- `butterfly/uncertainty.py` (limitation codes, status),
- `butterfly/policy.py` (rule types, verdicts),
- `butterfly/cli.py` (exit codes, `--strict`, `--require-complete`),
- `butterfly/config.py` (analysis budgets that can cause truncation).

## Required inputs

The analysis document's `limitations`, `coverage`, `unresolved` and `policy`
sections, and the intended user-visible behaviour.

## Rules

1. **Unknown stays unknown.** An unresolved construct produces a record with a
   category and a reason; it never becomes an edge or a default.
2. **Status is earned.** `COMPLETE` requires: no parse errors, no unsupported code
   files, no blocking unresolved references, no truncation, no cache staleness.
3. **Blocking vs informational is a deliberate classification.** Local-receiver and
   instance-attribute calls are informational; dynamic dispatch, dynamic SQL/URL,
   unresolved calls and unsupported languages are blocking.
4. **Verdicts are separate from findings.** `PASS` means "configured requirements
   satisfied", never "safe". Every report carries that note.
5. **`PARTIAL` cannot pass a strict gate.** `--strict` / `--require-complete` /
   `unknown_handling = fail` → exit 4.
6. **Exit codes are public API:** 0 success, 1 policy fail, 2 usage/config,
   3 operational, 4 incomplete. Changing them needs a schema/major bump.
7. **Policy files are validated strictly.** Unknown key, rule type or verdict is a
   configuration error (exit 2), never a permissive default.
8. **No decorated scores.** No probability, no weighted risk number, no
   "confidence 0.87".

## Common failure modes

- Adding a limitation code without classifying it blocking/informational.
- Treating a truncated traversal as complete because "the graph is small".
- Letting `--strict` pass when `analysis_status` is `PARTIAL` (this would defeat the
  product).
- Folding a policy verdict into findings so a finding disappears when policy is
  `ignore`.
- Changing an exit code without updating `docs/CLI_SPECIFICATION.md` and tests.

## Security considerations

A false "PASS" on a change that reaches a database column or an API consumer is the
worst possible output. When in doubt, prefer `UNKNOWN` over `PASS`, and say why.

## Testing expectations

- `python -m unittest tests.test_policy` (every rule type, strict handling,
  determinism, `PASS` is not a safety claim).
- `python -m unittest tests.test_cli` (exit codes 1/2/3/4, no ANSI in machine
  output, `--require-complete` on `PARTIAL`).
- `python -m unittest tests.test_scenarios` (dynamic-plugin exits 4 with
  `--strict`).

## Acceptance criteria

1. New limitation code documented in `docs/PRODUCT_SPECIFICATION.md` §6 and used in
   a test.
2. New rule type added to `ALLOWED_RULE_TYPES`, `docs/POLICY_RULES.md`, and a test.
3. Table of exit codes and the tests still agree.
4. `docs/THREAT_MODEL.md` unchanged unless the change alters a security property.

## References

- ADR 0005 (analysis contract and exit codes), `docs/POLICY_RULES.md`
- `docs/engineering/DEFECT_REGISTER.md` (DEF-0008), `docs/evaluation/ACCURACY_REPORT.md` §5
