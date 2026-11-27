# Blockers

Things that could not proceed, with the exact reason and what would unblock them.
A blocker is not a failure; claiming a blocked gate passed would be.

| ID | Blocker | Impact | Unblocked by |
|---|---|---|---|
| B-01 | **No Rust toolchain** (`cargo`/`rustc`/`rustup` absent, `~/.cargo` missing) | the mission's suggested Rust core cannot be compiled, tested, benchmarked or reviewed; unverifiable Rust was not written | an authorised toolchain install, or a machine with Rust |
| B-02 | **No mutation, fuzz, coverage or audit tooling** (mutmut, atheris, coverage.py, pip-audit, syft absent) | Phase 17 mutation/fuzz gates and Phase 18 SBOM gate are NOT_EXECUTED | dependency approval + install |
| B-03 | **Skill-discovery documentation unverified** (`antigravity.google/docs/skills` did not yield verifiable content; runtime discovery rules not inspectable) | cannot state that `skills/` is auto-discovered; both `skills/` and `.agents/skills/` are kept as copies | vendor documentation access, or an environment that reports its discovery paths |
| B-04 | **Global skill library not inspected** (`D:/Project/Skills`, 31 skills) | the mission's "171 unique" figure is unverified; local inventory is 140 | authorisation to read that path |
| B-05 | **Workspace is not a Git repository** | no commits, no history, no `git status` baseline for Butterfly itself; `commit`/`finishing-a-development-branch` skills unusable; CI cannot be triggered | the user running `git init` (deliberately not done by the agent) |
| B-06 | **CI never executed** | Linux/macOS verification and the cross-platform matrix are unproven; only Windows paths have run | a Git remote + CI runner access (push not authorised) |
| B-07 | **No real-repository evaluation corpus** | no precision/recall claim for real code; only labelled fixtures | human annotation effort over public repositories |
| B-08 | **No network in analysis** (by design) | SCIP import, advisory databases and remote baselines are unavailable at runtime | an explicitly authorised extension |
| B-09 | **`setuptools` absent** | `pip install -e .` fails (`Cannot import 'setuptools.build_meta'`); the `butterfly` console script and a wheel install are unverified locally. Only `python -m butterfly` from the checkout is verified | `pip install setuptools` (needs network) or a machine that has it |

## Blocked-but-not-fatal

These do not block the release classification, but block specific *claims*:

- the 1 000 000-node benchmark (memory) — claim limited to 100 000 nodes;
- subsecond warm analysis on a *medium* repository — claim limited to the 21-file
  fixture (0.344 s);
- ≥90% coverage of *all* critical modules — measured 86.1% (graph) and 81.9%
  (resolve) against a 90% target; reported as missed.
