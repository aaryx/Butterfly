# ADR 0002 — Zero runtime dependencies

- **Status:** Accepted
- **Date:** 2026-11-27

## Context

The suggested stack lists tree-sitter, petgraph, serde, clap, rayon, tracing,
proptest, insta and criterion. Each is a legitimate choice in Rust. In Python the
equivalent would be pytest, coverage, tree-sitter bindings, pydantic and a SQLite
driver (the last is in the standard library).

Butterfly must run in CI on Python repositories whose environments are hostile to
new dependencies, and it must not expand the supply-chain surface of the projects
that adopt it. A tool that reports on dependency risk while adding twenty
dependencies is self-refuting.

## Decision

The package declares **no runtime dependencies**. Everything is implemented with
the standard library:

| Need | Standard library facility |
|---|---|
| Python parsing | `ast` |
| SQLite cache | `sqlite3` |
| Hashing / canonical JSON | `hashlib`, `json` (sorted keys) |
| CLI parsing | `argparse` |
| Git | `subprocess` with fixed argv |
| Unit tests | `unittest` |
| Coverage | `trace` (`benchmarks/coverage.py`) |
| Benchmarking | `time`, `tracemalloc`, `statistics` (`benchmarks/bench.py`) |
| Config parsing | `json`, `configparser`, plus a documented key-only reader for `.env`/TOML |

`pyproject.toml` has no `dependencies` array and no optional extras that the core
imports.

## Consequences

- Installation is `pip install -e .` with nothing to resolve, and the tool works
  offline by construction.
- No transitive supply-chain surface: the audit surface is CPython and Git.
- Some capabilities are deliberately absent: YAML parsing, `$ref` resolution and
  non-Python syntax trees (roadmap items, to be added only with an explicit
  dependency decision recorded as a superseding ADR).
- Coverage measurement is slower than `coverage.py` and less precise (statement
  coverage only); the numbers in `docs/PERFORMANCE.md`/release gates are labelled
  accordingly.
- Property testing is hand-written (seeded random generators plus oracle
  comparisons) instead of Hypothesis/proptest.

## Alternatives considered

| Alternative | Why rejected |
|---|---|
| tree-sitter for multiple languages now | compiled dependency + grammar chain; multi-language is a milestone, not a prerequisite |
| pytest / coverage as dev dependencies | the mission's verification must be runnable with the interpreter alone; `unittest` + `trace` is sufficient and keeps the CI matrix trivial |
| PyYAML for OpenAPI/config | silently accepts ambiguous documents (duplicate keys, type coercion); a documented subset that refuses what it cannot parse is more honest for a correctness-first tool |
