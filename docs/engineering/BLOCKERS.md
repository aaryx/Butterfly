# Blockers

Things that could not proceed, with the exact reason and what would unblock them.
A blocker is not a failure; claiming a blocked gate passed would be.

| ID | Blocker | Impact | Unblocked by |
|---|---|---|---|
| B-01 | **No Rust toolchain** (`cargo`/`rustc`/`rustup` absent, `~/.cargo` missing) | the mission's suggested Rust core cannot be compiled, tested, benchmarked or reviewed; unverifiable Rust was not written | an authorised toolchain install, or a machine with Rust |
| B-02 | **External QA binaries absent (`mutmut`, `atheris`, `coverage`, `codeql`, `semgrep`, `pip-audit`)** | resolved for Python via stdlib harnesses (`benchmarks/mutate.py`, `benchmarks/fuzz.py`, `benchmarks/coverage.py`, `docs/sbom.cdx.json`); external C-extension fuzzing (`atheris`) and third-party SAST (`codeql`/`semgrep`) remain unavailable | optional dev install inside `.venv` |
| B-03 | **Skill-discovery documentation unverified** (`antigravity.google/docs/skills` did not yield verifiable content; runtime discovery rules not inspectable) | third-party skills remain quarantined from Git via `.gitignore` (`skills/*`, `.agents/skills`) | vendor documentation access |
| B-04 | **Global skill library (`D:/Project/Skills`, 31 skills)** | counted separately (`140` third-party local + `3` custom `butterfly-*` + `31` global = `174` total / `171` without counting custom duplicates), excluded from package build | n/a |
| B-05 | **Workspace Git history** — **RESOLVED locally** | local `git init -b main` and local phase commits created (zero remote push) | remote setup when publishing |
| B-06 | **CI runners never executed** | Linux/macOS verification and the cross-platform GitHub Actions matrix remain `NOT_EXECUTED`; only Windows 11 executed locally | a Git remote + CI runner access (push not authorised) |
| B-07 | **External public open-source GitHub repositories** | cloning `flask`/`click`/`requests`/`httpx`/`fastapi` is `BLOCKED` on network download authorization; empirical evaluation ran over an independently AST-labeled 247-call-site + 32-scenario local & self-hosting corpus | authorization to clone public repositories offline/online |
| B-08 | **No network in analysis** (by design) | SCIP import, advisory databases and remote baselines are unavailable at runtime | an explicitly authorised extension |
| B-09 | **`setuptools` / `build` absent offline** — **RESOLVED locally** | verified `python -m build --no-isolation`, `twine check dist/*`, editable install, clean venv wheel install & uninstall/reinstall, and outside-checkout `butterfly` execution via `.venv` + `tests/test_packaging.py` | resolved |

## Blocked-but-not-fatal

These do not block local engineering validation, but bound specific release claims:

- cross-platform Linux/macOS test runs — `NOT_EXECUTED` (B-06);
- external public open-source repository corpus — `BLOCKED` (B-07);
- editable/wheel install smoke test (`butterfly` console entry point) — `BLOCKED` (B-09);
- dense 1M-node graphs (chain 1M nodes / 1M edges measured at `1,384.8 MB`; dense 6M-edge 1M-node variant exceeds comfortable single-process Python allocation on a 7.3 GB host).
