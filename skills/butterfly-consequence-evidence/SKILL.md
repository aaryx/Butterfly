---
name: butterfly-consequence-evidence
description: Keep every Butterfly consequence explainable — evidence paths, resolution grades, rule ids, stable identifiers, snapshot-correct locations, and no fabricated prose — when changing impact.py, report.py, engine.py or the explain command.
---

# Butterfly consequence evidence

## Purpose

A finding without evidence is a rumour. This skill protects the property that
every reported consequence can be traced, re-read after a process restart, and
never acquires an invented source location or an LLM-written justification.

## Activation conditions

Load when changing:

- `butterfly/impact.py` (finding construction),
- `butterfly/report.py` (renderers, SARIF/Markdown/JSON),
- `butterfly/engine.py` (`save_analysis`, `load_analysis`, `explain` data),
- anything that renumbers, sorts or deduplicates findings.

## Required inputs

The analysis document (`butterfly analyze --format json`), or a failing evidence
assertion.

## Rules

1. **Every finding has a path** of real edges, or an explicit
   `unresolved_consequence` kind with the unresolved records that caused it.
2. **Every hop carries** edge kind, source, target, location, resolution grade and
   confidence grade.
3. **Rule identity.** A finding names the rule that selected it; a rule change
   changes findings visibly.
4. **Stable ids.** `IMPACT-0001…` is assigned after a deterministic sort by
   severity rank, depth, then qualified name. Identical input → identical ids.
5. **Snapshot-correct locations.** A location from the old graph cites the old
   revision; never mix a new-revision path with an old-revision line.
6. **No invented text.** Human output is rendered from the structured document.
   Any optional summary must be marked non-authoritative and must not add claims.
7. **No secrets, no excerpts.** Paths, lines, identifiers, verdicts only.
8. **Deduplication keeps the best path**: shortest, then highest resolution grade;
   extra paths may be recorded as corroboration but never change the id.

## Common failure modes

- Rendering a path in the wrong order (consequence → change instead of
  change → consequence).
- Re-sorting findings after numbering, so ids no longer match order.
- Dropping a finding's limitations when it is explained later.
- Adding a "why this matters" sentence in code that is not derived from evidence.
- Including a source excerpt in SARIF, leaking code into CI logs.

## Security considerations

Reports are often committed to CI logs. Treat every field as public: no absolute
paths, no environment values, no tokens, no source lines.

## Testing expectations

- `python -m unittest tests.test_impact` (evidence structure, stable ids).
- `python -m unittest tests.test_properties` (every finding has evidence or an
  explicit unknown; ids unique and ordered).
- `python -m unittest tests.test_cli` (report survives process restart; SARIF has
  locations; explain is an error for unknown ids).

## Acceptance criteria

1. A new finding type has a test asserting its path hops exist in the graph.
2. `butterfly explain <id>` reproduces the finding from the persisted document.
3. Two runs produce byte-identical JSON.
4. `docs/CLI_SPECIFICATION.md` §"Evidence" updated if the shape changed.

## References

- `docs/DOMAIN_MODEL.md` (Finding, PathEdge), `docs/CLI_SPECIFICATION.md`
- `docs/evaluation/ACCURACY_REPORT.md` §4
