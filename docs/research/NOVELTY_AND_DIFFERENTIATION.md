# Novelty and differentiation

## What Butterfly does not claim

- It is **not** the first call-graph or code-graph tool. Trailmark, CodeQL,
  Sourcegraph/SCIP, Pyright, rust-analyzer and many others precede it.
- It is **not** the first semantic diff. AST differencing has a long literature
  (ChangeDistiller, GumTree).
- It is **not** the first breaking-change detector for OpenAPI or protobuf.
  oasdiff and Buf exist, are mature, and do it better for their formats.
- It is **not** the first affected-test selector. Nx, Bazel, Pants, Ekstazi and
  STARTS precede it.
- It has **no measured real-world accuracy**. The evaluation in this repository is
  a labelled fixture suite.

Any claim beyond this section must be justified by the cited evidence in
`docs/evaluation/`.

## The bounded claim

Butterfly's contribution is the **composition**, and specifically four properties
that the surveyed tools do not combine:

### 1. Typed propagation keyed to the semantic change category
Not reverse reachability over "any edge", but a rule per change category naming the
edge kinds it may cross. Consequence: a body edit yields callers and tests, a
column removal yields SQL readers/writers, a response-field removal yields API
consumers — and containment never propagates. Verified by
`tests/test_impact.py::ContainmentTests` and the scenario fixtures.

### 2. Cross-layer nodes inside one traversable graph
Endpoints, tables, columns, configuration keys, events and declared workflows are
*first-class nodes*, so a single reverse traversal can go
column → SQL statement → service function → route handler → endpoint →
client call → declared workflow. Most tools stop at a layer boundary or treat the
boundary as metadata. Demonstration: `fixtures/scenarios/database-column-removed`
and `api-response-field-removed`.

### 3. Evidence and uncertainty as product surfaces
Every finding carries a real edge path with locations, resolution grades, the rule
id and the limitations. Unknowns are counted, categorised, blocking or
informational, and force `PARTIAL`. A strict policy cannot pass a partial analysis.
This is a *product* decision, expressed in the exit-code contract, not an internal
logging feature.

### 4. Adversarial honesty as the default
- Non-semantic changes produce no findings and say why.
- Unresolvable constructs are reported, never guessed.
- Severity is impact, never confidence.
- Accuracy numbers are published with their denominators (including the
  unflattering 61.9% call resolution rate).
- The test-selection plan states that unselected tests are not proven safe.

## What would falsify the differentiation

Stated so it can be checked:

1. If a surveyed tool already propagates per change category through cross-layer
   nodes to workflow declarations, property 1 and 2 collapse. Based on the
   documentation reviewed on 2026-11-27, none of Trailmark, CodeQL, Semgrep, Nx,
   oasdiff or Buf does (their scopes are graph queries, code queries, patterns,
   project tasks, and spec/schema compatibility respectively). This is a
   documentation-based finding, not an exhaustive market survey.
2. If a tool with the same composition exists and has published accuracy data,
   Butterfly's positioning must be revised to "an open implementation of X".
3. If the fixture-based accuracy does not generalise to real repositories, the
   value proposition shrinks to "honest limitation reporting", which is still
   useful but much smaller. `docs/evaluation/ACCURACY_REPORT.md` says exactly how
   much evidence exists.

## Differentiation that is deliberately *not* claimed

- speed (measured only on one machine and one 21-file fixture),
- language coverage (Python only),
- resolution precision (documented gaps, quantified),
- enterprise integration (no plugins, no hosted service, no editor extension).
