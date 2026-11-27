# ADR 0003 — Cache facts only; always recompute resolution

- **Status:** Accepted
- **Date:** 2026-11-27

## Context

Section 15 requires that incremental analysis produce results equivalent to a
clean full rebuild, and states explicitly: "If correctness cannot be guaranteed
for an invalidation case, fall back to a broader rebuild" and "Do not assume that
unchanged file contents mean unchanged semantic resolution."

Call-graph incrementality is genuinely hard: adding an import, renaming a module
or introducing a shadowing binding changes how *other, unchanged* files resolve.
Every real-world incremental analyser has had staleness bugs of exactly this kind.

## Decision

Persist **per-file extraction facts only**, keyed by
`(content sha256, adapter version, header/schema version)`. Whole-repository
resolution, differencing, impact, uncertainty and policy are recomputed on every
run.

Therefore:

- the cache can only change *speed*, never *results*;
- a stale entry is impossible in principle: the key is the content hash;
- cache corruption is handled by discarding the database (rebuild) rather than by
  repair;
- incremental == full rebuild is a structural property, and the test for it
  compares canonical JSON of both runs on randomised edit sequences
  (`tests/test_properties.py::IncrementalEditSequenceTests`).

`--no-cache` bypasses the cache entirely and must produce the identical document,
which is asserted in the same test class.

## Consequences

- Speedup is bounded by parsing cost, not by graph construction. Measured on the
  fixture: cold 0.560 s, warm 0.344 s, no-cache 0.410 s (see
  `docs/PERFORMANCE.md`); the win is real but modest at this scale, and it is not
  claimed to be more.
- No incremental graph storage means no invalidation logic to get wrong — the
  single most defect-prone component of a static analyser is absent.
- Large repositories re-resolve every run. If that becomes the bottleneck, the
  correct next step is a *resolution memo keyed by the full fact digest of all
  inputs*, which preserves the same invariant, and would need a new ADR.

## Alternatives considered

| Alternative | Why rejected for 0.1 |
|---|---|
| Cache the graph, invalidate by file mtime | mtime is not content; rename/shadowing changes break it silently |
| Cache the graph, invalidate by hash of changed files | misses resolution changes caused by *other* files |
| Cache resolution per module with dependency-tracked invalidation | possible, but every bug is a silent wrong answer; not acceptable before the invariants are proven at small scale |
