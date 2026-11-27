# Decision log

Chronological. Architectural decisions have ADRs; this log records the smaller
binding choices and the reasoning that is too short for an ADR.

| # | Decision | Why | Reversible? |
|---|---|---|---|
| D-01 | Python 3.14 stdlib-only reference implementation | no Rust toolchain; unverifiable Rust would be fabricated evidence (ADR 0001) | yes, with a conformance suite |
| D-02 | Zero runtime dependencies | supply-chain surface; offline CI | yes, via ADR |
| D-03 | Cache facts only, always re-resolve | invalidation bugs are silent wrong answers (ADR 0003) | yes, via ADR |
| D-04 | Typed propagation per change category | containment inflation and category blindness (ADR 0004) | no (product-defining) |
| D-05 | Severity = impact; confidence is a separate edge grade | prevents "high severity = certain" misreading | no |
| D-06 | Explicit `PARTIAL` status + `UNKNOWN` verdict + exit 4 | incomplete analysis must not pass a strict gate (ADR 0005) | no |
| D-07 | Global namespaces for endpoint/table/column/config/event/workflow | cross-layer analysis requires one entity per real-world object | no |
| D-08 | Code symbols module-qualified; path hash only on collision | prevents name collision; keeps ids stable across edits | no |
| D-09 | Duplicate edges become `corroborated_by` metadata | multiple evidence sources are a feature, not duplicates | no |
| D-10 | Containment edges never traverse | one-line body edits must not report the repository | no |
| D-11 | Git via subprocess with fixed argv, read-only plumbing | exact semantics, no dependency, testable safety | yes |
| D-12 | SQL parser: documented dialect subset, refuse the rest | a wrong table/column edge is worse than an unknown | yes |
| D-13 | OpenAPI: JSON only; YAML reported as unsupported | no YAML parser without a dependency; guessing YAML is unsafe | yes, with a parser |
| D-14 | Configuration keyed by attribute name across files | a rename must be visible as one entity changing | no |
| D-15 | `declared` vs `referenced` configuration keys | detects "declaration removed, reader remains" | no |
| D-16 | Policy rules are declarative JSON with strict validation | unknown policy must fail loudly, not default permissive | yes |
| D-17 | Test selection never executes tests | mission constraint; the plan states its own weakness | no |
| D-18 | `.butterfly/.gitignore` = `*` created on cache open | analysis must not dirty the user's `git status` | yes |
| D-19 | Unresolved categories are stable identifiers | users can filter/allow-list them; docs can reference them | no |
| D-20 | Local-receiver calls are `info`, not `blocking` | a method on an untracked value is usually a library object, and blocking every method call would make every analysis partial | yes (product call) |
| D-21 | Instance-attribute calls (`self.x.m()`) are `instance_attribute`, informational | same reasoning as D-20, discovered when `self._subscribers.get()` was mis-labelled as blocking | yes |
| D-22 | Benchmarks report medians/minima, no significance testing | no statistics library; honest about variance | yes |
| D-23 | No Rust source committed | unverifiable code misrepresents readiness | yes, when toolchain exists |
| D-24 | Custom skills limited to 3 (invariants, evidence, uncertainty/policy) | avoid duplicating docs; each covers a distinct failure mode | yes |

## Open questions (not decided, deliberately)

1. **Should container kinds (module/file) be filtered from findings?** (DEF-0007)
   It is a product decision about what "a module is affected" means.
2. **How should a repository with unavoidable dynamic constructs use `--strict`?**
   (DEF-0008) Options: allow-list with expiry, per-category `unknown_handling`, or
   change-scoped limitations.
3. **Where does the Rust port start?** Recommended: graph + cache first (the parts
   with the clearest conformance oracle), not the parser.
