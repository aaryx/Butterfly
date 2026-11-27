# Academic research relevant to Butterfly

Access date 2026-11-27. These are the research areas the design draws on. Where a
technique is implemented, the module is named; where it is not, the reason is
given. Citations are to the canonical papers/surveys; full references are in
`REFERENCES.md`.

## 1. Change impact analysis

Change impact analysis (CIA) is usually divided into **static** (dependency-based)
and **dynamic** (execution-based) approaches. The survey literature (Arnold &
Bohner; Li et al.'s systematic review) emphasises two persistent problems:
over-approximation from transitive closure, and the absence of ground truth for
evaluation.

Butterfly's design responses:

- **Over-approximation:** typed propagation (ADR 0004) instead of transitive
  closure over all edges; budgets with explicit truncation instead of unbounded
  closure.
- **Ground truth:** labelled fixtures with expected consequence sets
  (`fixtures/scenarios/*/expected.json`) and oracle-checked graph algorithms, plus
  an explicit statement that fixture accuracy is not real-world accuracy.

## 2. Program dependence graphs and slicing

The PDG (Ferrante, Ottenstein & Warren) and Weiser's slicing give the formal basis
for "what does this statement affect". Full PDG construction needs data-flow and
control-dependence analysis, which requires a real front end per language.

Butterfly implements a **coarse dependence graph**: calls, references, imports,
inheritance and cross-layer relations, with no intraprocedural data-flow. This is
weaker than a PDG but language-independent in shape, and every gap is reported as
an unresolved reference. Intraprocedural slicing is a roadmap item that would
require a Python-specific data-flow analysis; it is not claimed.

## 3. Call graph construction

The standard taxonomy (Grove & Chambers; Call graph construction in
object-oriented languages) ranks precision: CHA (class hierarchy analysis) < RTA
(rapid type analysis) < 0-CFA < k-CFA. Higher precision needs types and points-to
information.

Butterfly sits at the **syntactic + name-binding** level, below CHA: it resolves
module-qualified names, class-qualified methods and single/multiple inheritance
lookup, but performs no type inference for parameters or locals. The measured
consequence is explicit: 14 of 42 call sites in the fixture are on locally-typed
values and stay unresolved (category `local_binding`, informational). A CHA-style
upgrade using annotations is the cheapest next precision step and is on the
roadmap.

## 4. Dynamic dispatch, reflection and dynamic languages

Python's dynamic features (`getattr`, `eval`, `importlib`, monkey patching,
decorator registries, DI containers) are exactly where static analysis loses
soundness. The literature on analysis of dynamic languages (e.g. RPython/PyPy
analysis work, and the general "soundness for dynamic languages" line) agrees that
sound static analysis of unconstrained dynamic code is not achievable in practice.

Butterfly's position is the **explicit-unknown** one: dynamic constructs become
unresolved records with a category, count and blocking flag, they force `PARTIAL`,
and strict policy refuses to pass. It never pretends the graph is complete.

## 5. Regression test selection

RTS research (Rothermel & Harrold's framework; Ekstazi/STARTS as practical
systems) selects tests by dynamic dependencies recorded in previous runs, and
measures **inclusiveness** (no test that would fail is omitted) and **precision**
(few tests selected).

Butterfly implements *static* selection with two properties borrowed from that
literature:

1. **Inclusiveness is never claimed.** The plan says explicitly that unselected
   tests are not proven safe, and escalates to `full_suite_required` when evidence
   is weak (global fixture, lockfile, runner config, unresolved references).
2. **The metrics are the same ones**: recall, precision, selection ratio and
   fallback frequency are defined in `docs/evaluation/METHODOLOGY.md`. They are not
   yet measured against executed suites, because Butterfly does not execute tests;
   that gate is recorded as BLOCKED, not passed.

## 6. Incremental static analysis

Work on incremental analysis (IFDS/IDE with re-analysis, incremental points-to,
and build-system-driven incrementality) shows that correctness requires
dependency-tracked invalidation, and that incorrect invalidation produces silent
unsoundness.

Butterfly sidesteps the hard problem: only per-file **facts** are cached, keyed by
content hash, and resolution is always recomputed (ADR 0003). The literature's
warning is the reason: an invalidation bug is a *silent wrong answer*, which is the
one failure mode this product must not have.

## 7. Semantic differencing

Research on semantic patches and AST differencing (e.g. ChangeDistiller, GumTree)
establishes that tree-level matching plus move detection is far more accurate than
textual diff for identifying structural edits.

Butterfly does **not** implement tree edit distance. It compares hashes of
normalised structures (signature, body-without-docstring, decorators, constant
values) at the symbol level, which detects the categories it needs (added,
removed, body changed, signature changed, docstring-only) without tree matching.
Rename detection is a documented *heuristic* (removed + added with equal body hash
in the same module) and is reported as uncertain — deliberately weaker than
GumTree-style matching, and honest about it.

## 8. Uncertainty in static analysis

The soundness/completeness trade-off is the central theme of the static analysis
literature (Cousot & Cousot on abstract interpretation). Butterfly does not perform
abstract interpretation; it applies the *reporting* discipline of that tradition:
state the abstraction, state what it cannot see, and never let an unsound analysis
present itself as sound.

## 9. What the research did not support

- No evidence supports a claim that Butterfly's propagation rules are *calibrated*
  (i.e. that a `high` severity corresponds to a measurable failure probability).
  No probability is published, and severity is documented as potential impact.
- No published evaluation supports a claim that any static analyser's change
  impact is complete. Butterfly therefore does not make that claim either.
