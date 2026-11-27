# Engineering standards

These are binding for changes to this repository. They are written to be checkable
in review, not aspirational.

## Correctness first

1. **No fabricated evidence.** A claim in output, docs or a commit message must be
   traceable to code, a test or a recorded measurement. If it is not measured, say
   "not measured".
2. **Unknown stays unknown.** Any construct the analyser cannot resolve produces
   an unresolved record with a category and a reason. It never becomes an edge, a
   "safe" verdict, or a default.
3. **Severity ≠ confidence.** Severity is potential impact; confidence is an
   evidence grade on the edge. Never merge them, never emit a probability.
4. **Truncation is reported.** Every bounded search that hits its budget sets
   `truncated` and adds a reason.
5. **Determinism.** No wall-clock, PID, RNG or dict-ordering dependency may reach
   an id, a report field or an output order. All iteration that affects output is
   sorted.

## Change discipline

6. **A defect fix carries a regression test that fails before the fix.** No test is
   weakened to make a change pass; if an expectation was wrong, the test and the
   reason are updated together and recorded in `DEFECT_REGISTER.md`.
7. **The smallest coherent change.** No refactor bundled with a fix unless the fix
   requires it. No new abstraction without two concrete users.
8. **No dependency without an ADR.** The default answer is "implement the subset we
   can verify". `pyproject.toml` declares zero runtime dependencies.
9. **Public behaviour is specified before it is implemented** in
   `CLI_SPECIFICATION.md` / `ANALYSIS_CONTRACT.md`; a divergence is a defect in one
   of the two.

## Code

10. **Typed errors at the boundary.** Library code raises `ButterflyError`
    subclasses; the CLI maps them to exit codes. `except Exception: pass` is
    forbidden except for explicitly best-effort operations (writing the
    `.butterfly/.gitignore`), which must carry a comment.
11. **No unreviewed I/O.** Analysis modules read the repository only through
    `source.py`/`gitutil.py`. No module shells out except `gitutil.py`.
12. **No shell interpolation.** Subprocess argv is a list with a fixed template and
    validated variable parts.
13. **Bounded input.** Every loop over user data has a documented cap (file size,
    file count, AST depth, traversal depth/nodes, findings, unresolved records).
14. **Comments explain why, not what.** A comment that restates the code is
    removed; a comment that records a subtle invariant (edge direction, cache
    keying, snapshot isolation) is required.
15. **No dead code.** Unreachable branches after a `return` are removed (one such
    block was found and removed during review).

## Tests

16. **Tests assert behaviour, not implementation.** Prefer public entry points
    (`engine.analyze_repository`, the CLI) over private helpers.
17. **Negative assertions matter.** Every fixture asserts what must *not* be
    reported, not only what must be.
18. **Fixed seeds and printed reproduction data** for randomised tests.
19. **Every skipped test is documented** with the platform reason and the risk it
    leaves unverified.
20. **A passing suite is not a correctness proof.** Release decisions also weigh the
    defect register, the false-negative register and what is not measured.

## Security

21. Never execute analysed code, never import it, never run its tests or
    migrations.
22. Keep secrets out of output: keys and paths only, never values.
23. Validate every path against the analysis root; refuse escapes rather than
    normalising them away.
24. Read-only Git: no checkout/reset/clean/apply/stash/fetch/push; hooks, fsmonitor
    and external diff disabled.
25. Report a security issue privately (see `SECURITY.md`), never as a public issue.

## Documentation

26. **Docs describe what exists.** A capability is documented as IMPLEMENTED only
    when a test or a recorded run exercises it; otherwise it is roadmap.
27. **Numbers carry their provenance** (machine, dataset, command). Numbers without
    provenance are removed, not rounded.
28. **No marketing adjectives** that cannot be verified ("blazing", "industry
    leading", "zero bugs").

## Review protocol

29. Every finding from a review pass gets an entry in `DEFECT_REGISTER.md` with
    severity, evidence, root cause, remediation and status — even if the decision
    is to keep the current behaviour.
30. **Do not dismiss a finding because the tests pass.** Tests encode current
    expectations; a finding may show the expectation is wrong.
