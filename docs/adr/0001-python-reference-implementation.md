# ADR 0001 — Python reference implementation; Rust deferred

- **Status:** Accepted
- **Date:** 2026-11-27
- **Deciders:** Principal architect (single-agent run)

## Context

The mission's suggested stack is Rust-first (clap, serde, tree-sitter, petgraph,
SQLite, rayon, tracing, proptest, insta, criterion). The engineering environment
was audited before any code was written:

- `cargo`, `rustc`, `rustup`: not on `PATH`; `~/.cargo` does not exist.
- No network installation was authorised, and installing a toolchain is an
  authorisation boundary plus a supply-chain decision.
- Python 3.14.3 is installed; Git 2.56 and Node 24 are installed.

The mission also states: "Do not fabricate implementation evidence", "Do not claim
production readiness without verification", and "Do not add dependencies solely
because they appear in this suggested stack".

A Rust implementation written here could not be compiled, tested, benchmarked or
reviewed for panics. Every statement about it would have been unverified — the
exact failure mode the mission forbids. Merely writing plausible Rust and calling
it done would be fabrication.

## Decision

1. The **verified reference implementation is Python 3.14, standard library
   only** (zero runtime dependencies). It is the deliverable of this run.
2. The architecture is deliberately **boundary-preserving**: snapshots, facts,
   resolution, graph, differencing, impact, uncertainty, policy and reporting are
   separate modules with narrow interfaces, each of which maps to a Rust crate.
3. The Python implementation is the **conformance oracle** for any future Rust
   port: identical fixtures must produce identical node ids, edge sets, change
   sets, findings and policy verdicts. Diffs are compared on canonical JSON.
4. Rust is not abandoned; it is **blocked** and recorded as such in
   `docs/engineering/BLOCKERS.md`. No Rust source is committed, because
   unverifiable code in a repository is a liability and would misrepresent
   readiness.

## Consequences

Benefits:

- every claim in this repository is executable on the machine that produced it;
- evaluation, benchmarks and security tests measure real code paths;
- zero runtime dependencies eliminates a supply-chain surface entirely;
- the conformance-oracle strategy makes a future port a verification exercise
  with an executable specification instead of a rewrite.

Costs:

- single-language extraction: Python only, because the standard library has an
  `ast` module for Python and nothing comparable for other languages;
- performance: an interpreted engine is slower than a compiled one; the measured
  numbers in `docs/PERFORMANCE.md` are what they are, not projections;
- parallelism: no `rayon`; analysis is single-threaded in this run, and no
  concurrency complexity was introduced without a measured benefit;
- distribution: no static binaries; installation is `pip install -e .` or
  `python -m butterfly`.

## Alternatives considered

| Alternative | Why rejected |
|---|---|
| Write Rust and leave it uncompiled | Fabricates evidence; cannot be tested, benchmarked or reviewed |
| Install a Rust toolchain from the network | Unauthorised privileged installation; unverified toolchain provenance |
| Use tree-sitter via Python bindings | Introduces a compiled runtime dependency and a grammar build chain; the mission requires explicit authorisation for unreviewed dependencies, and the stdlib `ast` is sufficient for the first vertical slice |
| Go/TypeScript implementation | No advantage over Python here: neither adds multi-language parsing without dependencies, and both would still require a toolchain decision |

## Compliance

- This ADR is referenced from `README.md`, `docs/ARCHITECTURE.md` §10 and the
  engineering excellence report.
- `docs/engineering/TOOLCHAIN.md` records the audited environment.
- Reversal requires a working Rust toolchain and a conformance suite run against
  the Python oracle, and would be recorded as a superseding ADR.
