# Execution protocol

How work proceeds in this repository, and how a future session should continue it.

## Per-task loop

1. **Locate** the task in `MASTER_PLAN.md`; read its acceptance criteria.
2. **Activate skills** per `SKILL_ROUTING.md` (read only the relevant `SKILL.md`).
3. **Reproduce or specify** before changing code: a failing test, a fixture
   scenario, or an explicit statement of the behaviour being added.
4. **Implement the smallest coherent change** (standards §7).
5. **Verify** with the narrowest command that covers the change
   (`python -m unittest tests.test_x`), then the full suite once per batch.
6. **Record**: update `PROGRESS.md` (task id, commands, actual result), and
   `DEFECT_REGISTER.md` for any defect found or created.
7. **Checkpoint** at milestone boundaries: PROGRESS entry, DECISIONS entry for any
   architectural choice, BLOCKERS for anything that cannot proceed.

## Verification commands

| Purpose | Command | Expected |
|---|---|---|
| Full suite | `python -m unittest discover -s tests -t .` | `OK`, 165 tests, 1 documented skip |
| Syntax | `python -m compileall -q butterfly` | silent, exit 0 |
| Performance | `python benchmarks/bench.py` | markdown table, no exceptions |
| Coverage | `python benchmarks/coverage.py` | table + totals |
| CLI smoke | `python -m butterfly --path fixtures/butterfly-commerce-lab status` | human status output |

A change is not "done" until the affected command has been re-run *after* the last
edit and the actual output is pasted into the PROGRESS entry (or summarised with
its exit status).

## Evidence rules

- Paste real command output; never paraphrase a result as "passes".
- If a command cannot run (missing tool), write `NOT_EXECUTED` with the reason — do
  not substitute a weaker check and call it equivalent.
- A test count is not evidence of test quality; pair it with what the tests assert.

## Stop conditions

Stop and ask the user only for:

- destructive Git operations or pushes/publication,
- installing a toolchain or a package (supply-chain decision),
- network access beyond reading documentation,
- anything outside the workspace.

Everything else proceeds with a documented assumption recorded in `DECISIONS.md`.

## Checkpoint format

```markdown
### TASK-ID — short title
- Status: VERIFIED | IMPLEMENTED | BLOCKED
- Files: path/a.py, path/b.py, tests/test_x.py
- Commands: `python -m unittest tests.test_x` → OK (12 tests)
- Evidence: <one line of real output>
- Limits: <what is not covered>
```

## Handover to a new session

Read, in order: `CONTINUATION.md` → `PROGRESS.md` (last entries) → `BLOCKERS.md` →
`RELEASE_GATES.md`. Do not redo verified work; do not trust a status without running
the command that established it.

## Anti-patterns explicitly forbidden

- Marking a task VERIFIED because the file exists.
- Adding a capability to the README before a test exercises it.
- "Fixing" a failing assertion by relaxing it.
- Reporting a benchmark or coverage number that was not produced in this workspace.
- Creating a second source of truth for status (a doc that disagrees with
  `PROGRESS.md`).
