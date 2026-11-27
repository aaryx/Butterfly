# Skill routing

Task → skills to load. Load only the rows you need (progressive disclosure); the
inventory is 140 skills and loading it wholesale is both slow and distracting.

"Method" means the installed tool the skill names is unavailable, so only its
methodology is used (see `SKILL_INVENTORY.md` §3).

## Routing table

| Task | Primary skills | Supporting | Notes |
|---|---|---|---|
| Architecture decision | `software-designer`, `brainstorming` | `audit-overengineering`, `spec-to-code-compliance` | produce an ADR in `docs/adr/` |
| Planning a milestone | `writing-plans`, `executing-plans` | `verification-before-completion` | update `MASTER_PLAN.md` |
| Write/extend the Python adapter | `modern-python`, `ast-code-graph` (method) | `slicing-code-context` (method) | rules must be documented in `ANALYSIS_CONTRACT.md` |
| Resolution bug | `systematic-debugging` | `ast-code-graph` (method), `sharp-edges` | reproduce with a 5-line fixture first |
| Graph algorithm change | `graph-evolution`, `trailmark` (method) | `property-based-testing` | must pass the oracle test |
| Impact rule change | `graph-evolution`, `sharp-edges` | `spec-to-code-compliance` | add a rule test + scenario assertion |
| Contract adapter (SQL/OpenAPI/config/event) | `software-designer`, `ast-grep` (method) | `semgrep-rule-creator` (method) | declare the supported subset |
| Test selection | `test-driven-development`, `coverage-analysis` (method) | `regression-hunt` | never claim unselected tests are safe |
| Policy engine | `sharp-edges`, `spec-to-code-compliance` | `trailmark-review-gate` (method) | findings ≠ verdicts |
| Persistence/cache | `rust-best-practices` (principles), `systematic-debugging` | `property-based-testing` | incremental == full rebuild |
| CLI surface | `software-designer`, `unslop-writing` | `design`, `taste-skill` | terminal hierarchy only, no GUI |
| Security review | `sharp-edges`, `secure-workflow-guide`, `supply-chain-risk-auditor` | `differential-review`, `audit-context-building` | update `THREAT_MODEL.md` |
| Adversarial tests | `test-driven-development`, `property-based-testing` | `fuzzing-obstacles` (method) | fixtures over tooling |
| Performance | `rust-best-practices` (principles), `systematic-debugging` | `code-improver`, `structural-refactor` | measure before/after, record machine |
| Documentation | `open-sourcing`, `unslop-writing` | `diagramming-code`, `mermaid-diagrams` | no claims without a test/measurement |
| Independent review | `requesting-code-review`, `second-opinion`, `code-maturity-assessor` | `spec-to-code-compliance` | one role per pass; label it as sequential if no subagents |
| Release gates | `verification-before-completion`, `code-maturity-assessor` | `finishing-a-development-branch` (method) | BLOCKED ≠ PASSED |
| Skill authoring | `skill-creator`, `skill-engineer` | `writing-skills`, `skill-improver` | only for capability gaps |

## Conflict resolution rules

1. **Mission beats skill.** If a skill instructs installing a tool, using the
   network, or executing analysed code, the mission's constraints win.
2. **Correctness beats speed.** If `code-improver`/`simplify-codebase` conflicts
   with an invariant in `butterfly-graph-invariants`, the invariant wins.
3. **The more specific skill wins.** `modern-python` over generic `code-improver`
   for Python idioms.
4. **One review role per pass.** `second-opinion` and `requesting-code-review` are
   not run simultaneously on the same diff; overlapping reviewers produce duplicate
   findings and false confidence.
5. **Tool-backed skills are methodology-only here.** `trailmark`, `codeql`,
   `semgrep`, `ast-grep`, `cargo-fuzz`, `mutation-testing` cannot execute; their
   checklists are used, and the gate they would satisfy is recorded NOT_EXECUTED.

## Anti-patterns

- Loading a skill and following it *instead of* reading the code.
- Treating a skill's example output as evidence about this project.
- Quoting a skill's metric ("90% coverage") as if it described this repository.
