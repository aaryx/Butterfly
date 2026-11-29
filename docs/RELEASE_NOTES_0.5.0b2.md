# Butterfly `0.5.0b2` Release Notes (`butterfly-change-intelligence`)

**Status:** Maintenance release over the published `0.5.0b1` beta — **prepared, not published**
(`0.5.0b2`, `ADAPTER_VERSION = "0.5.1"`, `ANALYSIS_SCHEMA_VERSION = 1`)
**License:** Apache-2.0 (`LICENSE`, `NOTICE`)
**Runtime dependencies:** Zero third-party Python packages (`dependencies = []`, Python `>= 3.11` stdlib only)
**Source revision the artifacts were built from:** `93437bed6dd10ca6bd9fdab123a95d90e4889739` (clean tree)

---

## Scope & Safety Notice

> **Butterfly identifies *potential* consequences from static analysis and verified contract/runtime artifacts. It does NOT prove the absence of bugs, regressions, or test failures.**
>
> Adopt Butterfly in **report-only / non-blocking CI mode first** (`continue-on-error: true`, without `--strict`) to inspect repository `PARTIAL` limitations before enabling strict gating.

---

## Why this release exists

PyPI metadata is immutable. `0.5.0b1` was uploaded with `[project.urls]` pointing at
`https://github.com/butterfly-tools/butterfly`, a repository that does not exist, so every
"Homepage"/"Repository"/"Issues" link on the PyPI page for `0.5.0b1` returns `404`. The
same wrong origin was embedded in the SARIF driver metadata emitted by
`butterfly check --format sarif`. Neither defect can be repaired in place: the only way to
give users correct links is a new version.

Live confirmation from the PyPI JSON API before this release (2026-11-29):

```text
name butterfly-change-intelligence   version 0.5.0b1
project_urls {"Documentation": "https://github.com/butterfly-tools/butterfly#readme",
              "Issues": "https://github.com/butterfly-tools/butterfly/issues",
              "Repository": "https://github.com/butterfly-tools/butterfly"}
releases ['0.5.0b1']
```

## Changes

There is **no product or analysis behaviour change**. The graph, resolution, propagation,
policy, uncertainty and CLI semantics are identical to `0.5.0b1`; `ANALYSIS_SCHEMA_VERSION`
and `ADAPTER_VERSION` are unchanged.

- **Project URLs (`pyproject.toml`)** now declare all five links against
  `https://github.com/aaryx/Butterfly`:
  `Homepage`, `Repository`, `Documentation` (`#readme`), `Issues`, `Changelog`
  (`blob/main/CHANGELOG.md`).
- **SARIF `informationUri` (`butterfly/report.py`)** now emits
  `https://github.com/aaryx/Butterfly`.
- **Package version** `0.5.0b1` → `0.5.0b2` in `pyproject.toml` and
  `butterfly/__init__.py`, with `docs/sbom.cdx.json` advanced to `version: 7`.
- **CI actions moved off the deprecated Node.js 20 runtime.** Every pin was resolved
  from the tag through the GitHub API and confirmed to declare `using: node24`:

  | Action | Was | Now | Pin |
  |---|---|---|---|
  | `actions/checkout` | `v4.4.0` | `v7.0.1` | `3d3c42e5aac5ba805825da76410c181273ba90b1` |
  | `actions/setup-python` | `v5.6.0` | `v7.1.0` | `6d4fd22b20465ccc0f7354476588e8df7c9ca0e0` |
  | `actions/upload-artifact` | `v4.6.2` | `v7.0.2` | `cf430e030ddbb5b0abf93d22962f4752f3646cd9` |
  | `actions/download-artifact` | `v4.3.0` | `v8.0.2` | `9000827ccba6bdab643e8b6fd33ac0654aef8333` |
  | `github/codeql-action/upload-sarif` | `v3` | `v4.39.5` | `915412ff23e8b7659517e607487dbeae018f2934` |

  Compatibility was checked against each action's own `action.yml` and release notes:
  `checkout` v7 only changes behaviour for `pull_request_target`/`workflow_run` fork
  checkouts (not used here); `setup-python` v7 removed the unused `pip-install` input;
  `upload-artifact` v7 adds opt-in `archive: false`; `download-artifact` v8 now **fails
  on digest mismatch by default**, which the publishing workflow states explicitly.
- **Publishing workflow (`publish-pypi.yml`)** no longer carries stale defaults for the
  release tag, commit or version — all three are required inputs with no default. Inputs
  are format-validated, `release_tag` must equal `v<version>`, and both
  `pyproject.toml` and `butterfly/__init__.py` must declare the requested version before
  anything is uploaded. `id-token: write` remains scoped to the publishing job only, and
  the job still publishes the already-reviewed release assets without rebuilding.
- **Packaging CI (`ci.yml`)** scopes `twine check` to real distributions
  (`dist/*.whl dist/*.tar.gz`).
- **Regression guards added (`tests/test_packaging.py`)** : the declared project URLs must
  be exactly the five expected labels and must point at
  `https://github.com/aaryx/Butterfly`, and `butterfly/__init__.py.__version__` must equal
  `pyproject.toml`'s `version`. Both defects of this release would fail the suite.

## Distribution artifacts & verification

| File | Size (bytes) | SHA-256 | `twine check --strict` |
|---|---:|---|---|
| `butterfly_change_intelligence-0.5.0b2-py3-none-any.whl` | `197,439` | `7e0eaab343b2099377190472db398daa832f5d28dd139442320cd00aa13454f3` | `PASSED` |
| `butterfly_change_intelligence-0.5.0b2.tar.gz` | `274,597` | `6454ffce7711f9e5e0aabf16d759cd3177ed32bdafb44cb8087924df6779328c` | `PASSED` |

- **CycloneDX 1.5 SBOM:** [`docs/sbom.cdx.json`](sbom.cdx.json) (`version: 7`,
  SHA-256 `a5086ef3d44f7b6e3ca9346d7a4ac69bdcf5b2c68307b28cc9331abd655ab53b`)
- **Provenance manifest:** [`docs/RELEASE_PROVENANCE_0.5.0b2.json`](RELEASE_PROVENANCE_0.5.0b2.json)

**Verification actually executed on the built artifacts and the tagged source:**

- `python -m unittest discover -s tests -t .` → **`280` tests, `OK (skipped=1)`** (the documented
  Windows symlink-privilege skip); `0` failures.
- Mutation campaign `python benchmarks/mutate.py --json` → **`106/106` KILLED**
  (`mutation_score = 1.0`, `survived = 0`, `timeout = 0`, `error = 0`, `502.8 s`).
- Multi-OS CI [`46250372442`](https://github.com/aaryx/Butterfly/actions/runs/46250372442) on
  `93437be` → **8/8 jobs success** (`ubuntu-latest`, `windows-latest`, `macos-latest` ×
  `py3.11`/`py3.13`, benchmark smoke, build sdist and wheel), with **no Node.js 20
  deprecation annotations** (only macOS arm64 capacity notices).
- Generated metadata inspected inside both distributions: `Version: 0.5.0b2`,
  `Requires-Python: >=3.11`, `Requires-Dist:` absent, and exactly the five `Project-URL`
  fields listed above.
- **Provenance of contents:** every packaged `butterfly/*.py`/`*.cjs` file in the wheel
  (`33` files) and in the sdist (`33` files) is byte-identical to `git show 93437be:<path>`,
  with no packaged source file that is absent from that commit.
- Clean virtual environments **outside the checkout**: `pip install` of the wheel and of the
  sdist both succeed, `import butterfly` resolves to `site-packages`, and
  `butterfly --version` → `butterfly 0.5.0b2`; `--help` lists all 25 subcommands.
- README quick start reproduced with the installed wheel against the bundled fixture:
  `analyze` → `PARTIAL`, 7 potential breakages, 2 blocking limitations
  (`DYNAMIC_CONSTRUCTS`, `UNRESOLVED_REFERENCES`); `explain IMPACT-0001` →
  `confirmed_dependency` via `calls`; `tests` → 3 selected + full-suite escalation;
  `check --strict` → exit `4`; `check` → exit `0`.
- Optional TypeScript backend: `butterfly backend doctor typescript` → `ready`,
  `version=ts-5.9.3` in an installed wheel when `BUTTERFLY_TS_BACKEND` points at an
  installation of `typescript@5.9.3` (Node `v24.14.1`); a two-file TypeScript repository
  then analysed `3` files with the cross-file edge `src.util.add -> src.main` resolved and
  status `COMPLETE`.
- Project URLs: `https://github.com/aaryx/Butterfly`, `.../issues` and `...#readme` all
  answered `200`; `https://github.com/aaryx/Butterfly/blob/main/CHANGELOG.md` answered
  `503` **from this machine only** — `https://github.com/actions/checkout/blob/main/README.md`
  answered the same `503`/`Unicorn!` error page in the same browser, and `CHANGELOG.md`
  exists at that path (`12,643` bytes via the GitHub API, `raw.githubusercontent.com`
  returns `200`). The github.com HTML blob renderer was unavailable to this host; the link
  itself is correct.

## Known limitations (unchanged from `0.5.0b1`)

1. Dynamic dispatch (`obj[k]()`, `eval`, `import_module(var)`) stays explicitly unresolved
   and forces `PARTIAL` rather than guessing an edge.
2. `PARTIAL` never passes a strict gate: on the acceptance fixture `check --strict`
   exits `4` by design.
3. Languages are opt-in through `.butterfly/config.json` (`init` writes `["python"]`);
   TypeScript/JavaScript files are classified `unsupported` until they are enabled, which
   forces `PARTIAL`.
4. The TypeScript backend is resolved from the Butterfly installation and
   `BUTTERFLY_TS_BACKEND`, deliberately not from the analysed repository.
5. Cryptographic artifact signatures (Sigstore/GPG) remain future work; SHA-256 digests,
   provenance JSON, SBOM, PEP 740 attestations (added by PyPI on upload) and SHA-pinned
   workflows are provided.

## Install (after this version is published — it is **not** on PyPI yet)

```bash
python -m pip install --pre "butterfly-change-intelligence==0.5.0b2"
butterfly --version   # butterfly 0.5.0b2
```
