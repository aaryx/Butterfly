# Contributing

Thank you for considering it. This project values **verifiable correctness** over
feature count; a small, well-tested change is worth more than a large one with
unverified claims.

## Before you start

Read, in this order:

1. `AGENTS.md` — the non-negotiable rules (short).
2. `docs/engineering/ENGINEERING_STANDARDS.md` — the coding and review contract.
3. `docs/ANALYSIS_CONTRACT.md` and `docs/CLI_SPECIFICATION.md` — what the tool
   promises.
4. `docs/engineering/CONTINUATION.md` — current state and next tasks.

## Setup

```bash
python -m unittest discover -s tests -t .     # must pass before and after
```

Requirements: Python 3.11+ and Git. There is nothing to install — no runtime
dependencies, no dev dependencies.

## Making a change

1. **Open (or find) an issue** describing the behaviour, not just the fix.
2. **Write the failing test first.** For an analysis rule, add a fixture overlay in
   `fixtures/scenarios/` and assert both what must be reported and what must not.
3. **Implement the smallest coherent change.** No bundled refactors.
4. **Run the full suite.** Then run the affected benchmark if you touched graph or
   resolution code.
5. **Update the documents that describe the behaviour** — the specification, the
   analysis contract, the language support matrix. A behaviour change without a doc
   change will be rejected.
6. **Record it**: `docs/engineering/PROGRESS.md` (command + real result) and, for a
   defect, `docs/engineering/DEFECT_REGISTER.md`.

## What gets rejected

- A change that makes a test pass by relaxing its assertion.
- A new dependency without an ADR (`docs/adr/`).
- Output that claims safety, certainty or probability without calibration.
- A capability advertised in the README before a test exercises it.
- A benchmark or coverage number without the command and machine that produced it.
- Formatting-only reformatting of untouched files.
- Code that executes, imports or tests the analysed repository.

## Style

- Python 3.11+ syntax, `from __future__ import annotations`, dataclasses for
  domain types, typed error classes at boundaries.
- Deterministic iteration: sort before serialising or reporting.
- Docstrings state invariants and *why*, not what the next line does.
- Keep functions small enough to test without mocks; prefer real temp Git
  repositories (`tests/support.py`) over mocking Git.

## Tests

- `unittest`, discovered with `python -m unittest discover -s tests -t .`
- One module per concern; use `tests.support.TempRepoCase` for anything needing a
  real repository.
- Every fixture scenario asserts negative cases too (no invented edges).
- Randomised tests use fixed seeds and print the seed on failure.
- A skipped test must state, in the code, why the platform prevents it.

## Security

Report vulnerabilities privately — see `SECURITY.md`. Never include a real secret in
a fixture; use obviously fake values and put them in a file the test creates.

## Commit messages

Describe the *why* and the effect. Reference the defect or task id (`DEF-0007`,
`P2-03`). Do not describe work that has not been verified.

## License

By contributing you agree that your contribution is licensed under Apache-2.0.
