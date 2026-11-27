## Summary

<!-- Describe what this change does and why. -->

## Honesty & Safety Checklist

- [ ] No analyzed repository code is imported or executed (`AGENTS.md` rule 1)
- [ ] Zero third-party Python runtime dependencies added without an ADR (`AGENTS.md` rule 12)
- [ ] Unknowns stay `PARTIAL`/unresolved rather than fabricated edges
- [ ] Deterministic output verified (no clock/PID/dict-ordering leakage)
- [ ] Existing and new tests pass (`python -m unittest discover -s tests -t .`)
