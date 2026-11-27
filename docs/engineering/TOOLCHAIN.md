# Toolchain

Audited at the start of this run, before any file was modified.

## Environment

| Item | Value | Evidence |
|---|---|---|
| OS | Windows 11 (10.0.26300) | `platform.platform()` |
| Architecture | AMD64, 12 logical CPUs | `platform.machine()`, `os.cpu_count()` |
| Shell | Git Bash (MINGW64) | `bash --version` through the agent's terminal |
| Python | 3.14.3 | `python --version` |
| Git | 2.56 | `git --version` |
| Node | 24.x | `node --version` |
| Bun | 1.4.2 | `bun --version` |
| Rust | **absent** | `cargo`, `rustc`, `rustup` not on `PATH`; `~/.cargo` missing |
| pytest | not installed | `python -m pytest --version` fails |
| coverage.py | not installed | `python -m coverage` fails |
| mutation tooling | not installed | `mutmut`, `cosmic-ray` absent |
| fuzzers | not installed | `atheris`, `cargo-fuzz`, `afl` absent |
| CodeQL / Semgrep | not installed | no binaries on `PATH` |
| setuptools | **absent** | `pip install -e .` fails: `Cannot import 'setuptools.build_meta'`; installing it needs network access |

## Consequences for this run

1. **Rust is impossible to verify** → the reference implementation is Python
   (ADR 0001). No Rust source is committed, because unverifiable code misrepresents
   readiness.
1a. **Editable install cannot be verified here**: `setuptools` is missing, so
   `python -m pip install -e .` fails at the build backend. The verified way to run
   Butterfly is `python -m butterfly` from the checkout; the entry-point script is
   only verified by CI configuration, not by a local install (B-09).
2. **Tests use `unittest`** (stdlib) because pytest is unavailable and adding a
   dependency was not authorised for verification (`pyproject.toml` has no
   dev-dependency group).
3. **Coverage uses `trace`** (`benchmarks/coverage.py`) — statement coverage only,
   and it cannot instrument subprocess CLI runs, so the harness replays a CLI
   sequence in-process to measure `cli.py`.
4. **Benchmarks use `time`/`tracemalloc`** (`benchmarks/bench.py`) — medians and
   minima, no statistical testing.
5. **No mutation or fuzz campaign was executed.** Both gates are reported as
   NOT_EXECUTED in `RELEASE_GATES.md`; neither is claimed as passing.
6. **Cross-platform verification is Windows-only.** Linux and macOS CI workflows
   are written but have not run (`RELEASE_GATES.md` rows marked NOT_VERIFIED).

## Project commands (all verified to work here)

```bash
python -m unittest discover -s tests -t .     # 165 tests
python -m butterfly --help
python benchmarks/bench.py                    # performance
python benchmarks/coverage.py                 # statement coverage
python -m compileall -q butterfly            # syntax check
```

There is no formatter or linter to run: the project has no dependency on `black`,
`ruff` or `mypy`, and none is installed. Style is enforced by review against
`ENGINEERING_STANDARDS.md`, not by a tool. This is stated plainly so the absence of
a lint gate is not mistaken for a passing lint gate.

## What would be needed for the full mission gates

| Gate | Missing tool | Action required |
|---|---|---|
| `cargo fmt/clippy/test/build` | Rust toolchain | authorised install or a machine with Rust |
| mutation testing | mutmut / cosmic-ray (+ dependency approval) | install and configure, then measure |
| fuzzing | atheris | install, then run a bounded campaign on the documented boundaries |
| dependency audit | `pip-audit` | install; note that there are zero runtime dependencies |
| SBOM | `cyclonedx-py` / `syft` | install, generate on release candidate |
| Linux/macOS verification | CI runners | push to a remote (not authorised in this run) |
