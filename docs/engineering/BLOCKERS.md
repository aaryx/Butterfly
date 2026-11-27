# Blockers

Things that could not proceed, with the exact reason and what would unblock them.
A blocker is not a failure; claiming a blocked gate passed would be.

| ID | Blocker | Impact | Unblocked by |
|---|---|---|---|
| B-01 | **No Rust toolchain** (`cargo`/`rustc`/`rustup` absent, `~/.cargo` missing) | the mission's suggested Rust core cannot be compiled, tested, benchmarked or reviewed; unverifiable Rust was not written | an authorised toolchain install, or a machine with Rust |
| B-02 | **External QA binaries absent (`mutmut`, `atheris`, `codeql`, `semgrep`, `pip-audit`)** | resolved for Python via stdlib harnesses (`benchmarks/mutate.py`, `benchmarks/fuzz.py`, `benchmarks/coverage.py`, `docs/sbom.cdx.json`) plus dev-only `.venv` `coverage==7.17.5` (`--branch`); external C-extension fuzzing (`atheris`) and third-party SAST (`codeql`/`semgrep`) remain unavailable | optional dev install inside `.venv` |
| B-03 | **Skill-discovery documentation unverified** (`antigravity.google/docs/skills` did not yield verifiable content; runtime discovery rules not inspectable) | third-party skills remain quarantined from Git via `.gitignore` (`skills/*`, `.agents/skills`) | vendor documentation access |
| B-04 | **Global skill library (`D:/Project/Skills`, 31 skills)** | counted separately (`140` third-party local + `3` custom `butterfly-*` + `31` global = `174` total / `171` without counting custom duplicates), excluded from package build | n/a |
| B-05 | **Workspace Git history** — **RESOLVED locally** | local `git init -b main` and local milestone commits created (zero remote push) | remote setup when publishing |
| B-06 | **CI runners never executed** | Linux/macOS verification (`wsl` / Docker Linux unavailable on host) and cross-platform GitHub Actions matrix remain `NOT_EXECUTED`; only Windows 11 executed locally | a Git remote + CI runner access (push not authorised) |
| B-07 | **External public open-source GitHub repositories** — **RESOLVED locally** | cloned Python (`requests`, `click`, `httpx`, `flask`, `fastapi`) and TS/JS (`colinhacks/zod`, `tj/commander.js`, `sindresorhus/got`, `honojs/hono`) read-only under `.eval-corpus/` (never executed, gitignored); ran independent evaluation over `320` Py + `367` TS call sites and `52` Py + `51` TS commits | resolved |
| B-08 | **No network in analysis** (by design) | SCIP import, advisory databases and remote baselines are unavailable at runtime | an explicitly authorised extension |
| B-09 | **`setuptools` / `build` absent offline** — **RESOLVED locally** | verified `python -m build --no-isolation`, `twine check dist/*`, editable install, clean venv wheel install & uninstall/reinstall, and outside-checkout `butterfly` execution via `.venv` + `tests/test_packaging.py` | resolved |

## Blocked-but-not-fatal

These do not block local engineering validation, but bound specific release claims:

- cross-platform Linux/macOS test runs — `NOT_EXECUTED` (B-06);
- external public open-source repository corpus — **RESOLVED locally** (`B-07`, `docs/evaluation/EXTERNAL_EVALUATION.md`);
- editable/wheel install smoke test (`butterfly` console entry point) — **RESOLVED locally** (`B-09`, `tests/test_packaging.py`);
- dense 1M-node graphs (chain 1M nodes / 999,999 edges measured at `763.5 MB` peak / `24.092 s` build / `0.00050 s` reverse BFS; dense 6M-edge 1M-node variant exceeds comfortable single-process Python allocation on a 7.3 GB host).
