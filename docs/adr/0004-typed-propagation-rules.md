# ADR 0004 — Typed propagation rules; severity is impact, never confidence

- **Status:** Accepted
- **Date:** 2026-11-27

## Context

The naive implementation of "what depends on this change" is: take the changed
node, run reverse reachability over every edge, report everything reached. That
has two failure modes:

1. **Containment inflation.** If `defines` edges are traversed, changing a
   function body reaches its class, module, package and repository, and then
   everything those contain. A one-line edit reports the whole repository.
2. **Category blindness.** Removing a database column, removing a response field,
   changing a function body and reformatting a docstring is not the same event, but
   a single "impacted" relation treats them identically.

The mission also forbids decorative risk scores ("Do not simply multiply arbitrary
factors into a decorative risk score") and requires separating severity from
confidence.

## Decision

1. Propagation is defined **per change category** in `impact.RULES`: each rule
   names the edge kinds it may traverse, a severity, and a rationale. There is no
   global traversal.
2. **Containment edges (`defines`, `contains`) are never traversed.** They exist
   to answer "what does this module contain", not "what depends on this".
3. Results carry a **consequence kind** — `confirmed_dependency`,
   `potential_consequence`, `unresolved_consequence` — derived from edge
   resolution, not from severity.
4. Severity is **potential impact if the relationship holds at runtime**. Confidence
   is a separate evidence grade on the edge. High severity + heuristic resolution
   is a legitimate, common finding; it is shown as such.
5. No numeric risk score is computed. Ordering is by severity rank, then depth,
   then qualified name — deterministic and explainable.

## Consequences

- A body change produces few, low-severity findings (callers and tests) instead of
  a repository-wide list — verifiable with `fixtures/scenarios/formatting-only`
  and `signature-change`.
- Adding a change category requires a rule with an explicit edge-kind list and a
  test; it cannot inherit traversal behaviour by accident.
- Severity is not a probability and is documented as such in every report footer.
- Some real consequences are missed when the relevant edge kind cannot be resolved
  (e.g. a call on a parameter). Those appear as unresolved records, not as silent
  omissions.

## Alternatives considered

| Alternative | Why rejected |
|---|---|
| Maximise recall: traverse every edge, dedupe at the end | reports the repository for any edit; destroys trust |
| Weighted score (0–100) per finding | uncalibrated, unfalsifiable, encourages tuning to look good |
| Confidence folded into severity | conflates "might be wrong" with "would be bad" |
