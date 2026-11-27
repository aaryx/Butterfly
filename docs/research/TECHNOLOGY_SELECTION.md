# Technology selection

Each decision states the criterion, the options, the choice and the evidence. The
binding constraints throughout were: no network dependency at runtime, no
unverifiable claims, and no dependency without a demonstrated need.

## 1. Implementation language

| Candidate | Verdict |
|---|---|
| Rust | first choice by the mission; **blocked** — no toolchain in the environment, installation unauthorised and unverifiable (ADR 0001) |
| Python 3.14, stdlib only | **chosen** — installed, verified, zero dependencies, has `ast` and `sqlite3` |
| TypeScript | would add a Node runtime dependency for analysis; no benefit for Python source |
| Go | no parser for Python without a dependency, no advantage here |

## 2. Parser

| Candidate | Verdict |
|---|---|
| CPython `ast` | **chosen** — exact grammar for the target language, no dependency, positions and docstrings preserved |
| tree-sitter | better for multi-language; compiled dependency + grammar chain; roadmap when a second language arrives |
| `libcst`/`parso` | third-party, formatting-preserving; unnecessary (we never rewrite code) |

Consequence: extraction is language-locked to Python in 0.1, which the language
support document states plainly.

## 3. Graph representation

`dict`-of-dicts with dual adjacency indexes (ADR detail in
`ALGORITHM_EVALUATION.md` §1). Rejected: `networkx` (dependency, determinism
concerns), SQLite-as-graph (traversal latency), petgraph (no toolchain).

## 4. Persistence

| Candidate | Verdict |
|---|---|
| SQLite via `sqlite3` | **chosen** — transactional, corruption-detectable, zero dependency |
| JSON files only | rejected for the fact cache (no atomic multi-row update, no integrity check) |
| LMDB/duckdb | dependency; unwarranted |

JSON is still used for the index and the last analysis because those artefacts are
meant to be readable, diffable and disposable.

## 5. Git integration

| Candidate | Verdict |
|---|---|
| `git` subprocess with fixed argv | **chosen** — exact semantics, no dependency, read-only plumbing, `--no-optional-locks`, hooks disabled |
| `pygit2`/`dulwich` | dependency; would reimplement Git's object model for no gain |
| reading `.git` directly | fragile across formats (packfiles, alternates, worktrees) |

## 6. CLI framework

`argparse` (stdlib). Rejected `click`/`typer` (dependencies, no capability needed).
Consequence: help text is hand-written and tested (`tests/test_cli.py`).

## 7. Serialisation

`json` with sorted keys and a canonical `canonical_json()` helper. Rejected
`orjson`/`msgspec` (dependency, speed not the bottleneck). Determinism matters more
than throughput here, and identical inputs must produce byte-identical output.

## 8. Testing

| Candidate | Verdict |
|---|---|
| `unittest` | **chosen** — stdlib, discovery works, subprocess-level CLI tests easy |
| pytest | dependency; would be the natural choice in a project that already has it |
| Hypothesis | dependency; property tests are hand-written with fixed seeds and printed reproduction data |
| `coverage.py` | dependency; `benchmarks/coverage.py` uses `trace` and reports statement coverage |

## 9. Benchmarking

`time.perf_counter` + `tracemalloc` + `statistics`. Rejected `criterion`
(Rust-only) and `pytest-benchmark` (dependency). Consequence: no statistical
significance testing; medians and minima only, stated as such.

## 10. Documentation and diagrams

Markdown only. Diagrams are ASCII/mermaid in Markdown; no image build step, so
documentation cannot drift from a generated artefact that is not committed.

## 11. CI

GitHub Actions on a Windows/Linux/macOS matrix, `permissions: contents: read`, one
job per concern (format-equivalent check, lint-equivalent check, tests, benchmark
smoke, CLI smoke). No action runs untrusted PR code with secrets.

## 12. Rejected "suggested stack" items and why

| Suggested | Why not used |
|---|---|
| clap | `argparse` covers the surface |
| serde | `json` + dataclasses |
| petgraph | custom graph with documented invariants |
| rayon | no measured need; single-threaded analysis |
| tracing | stderr diagnostics plus `BUTTERFLY_DEBUG` |
| proptest / insta | hand-written property tests; deterministic JSON compared directly |
| criterion | `benchmarks/bench.py` |
| tree-sitter | language-locked to Python in 0.1 |

This is the documented "do not add dependencies solely because they appear in the
suggested stack" decision, not an oversight.
