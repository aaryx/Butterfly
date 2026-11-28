# Butterfly `0.5.0b1` Release Notes (`butterfly-change-intelligence`)

**Status:** Initial Public Beta Release Candidate (`0.5.0b1`, `ADAPTER_VERSION = "0.5.1"`)  
**License:** Apache-2.0 (`LICENSE`, `NOTICE`)  
**Runtime dependencies:** Zero third-party Python packages (`dependencies = []`, Python `>= 3.11` stdlib only)

---

## Scope & Safety Notice

> **Butterfly identifies *potential* consequences from static analysis and verified contract/runtime artifacts. It does NOT prove the absence of bugs, regressions, or test failures.**
>
> Adopt Butterfly in **report-only / non-blocking CI mode first** (`continue-on-error: true`, without `--strict`) to inspect repository `PARTIAL` limitations before enabling strict gating.

---

## Key Capabilities in `0.5.0b1`

- **Non-executing semantic analysis:** Python AST + contracts (`SQL`, `OpenAPI JSON`, `.env`/`.toml`/`.json`/`.ini`/`.yaml`) with zero third-party Python dependencies and strictly read-only Git plumbing.
- **Optional TypeScript & JavaScript support:** Isolated non-executing Node `ts.CompilerHost` subprocess (`typescript@5.9.3`, Apache-2.0) with `ts_typechecker` call-target fallback and barrel re-export surface tracking (`NodeKind.MODULE` signature hashing).
- **Multi-repo workspace federation & architectural governance:** Cross-repo HTTP/EventBus/SDK bridges (`butterfly workspace`), architectural layer/isolation/cycle checks (`butterfly architecture`), runtime telemetry/coverage fusion (`butterfly evidence`), and bounded Git evolution (`butterfly history`, `butterfly evolution`).
- **Honest uncertainty & policy separation:** Unresolvable dynamic calls, missing repos, and unanalyzed languages force `PARTIAL` status (`check --strict` exits `4` instead of claiming safety).

---

## Compatibility Matrix

| Runtime | Supported / Tested |
|---|---|
| **Python** | `>= 3.11` (verified on `3.11`, `3.13` across Ubuntu/Windows/macOS; local `3.14.3` Windows 11) |
| **TypeScript / JavaScript (Optional)** | Node LTS (`v24.14.1` tested locally) + `typescript@5.9.3` under `.butterfly-backends/ts/` |
| **Git** | Standard Git with `git cat-file --batch` |

---

## Distribution Artifacts & Verification

| File | Size (bytes) | SHA-256 | `twine check` |
|---|---:|---|---|
| `butterfly_change_intelligence-0.5.0b1-py3-none-any.whl` | `197,140` | `9999BB985FDA4D280547A097EA2B841C56586F3BBBD87D50741EF7E249D815CA` | `PASSED` |
| `butterfly_change_intelligence-0.5.0b1.tar.gz` | `273,771` | `ACA93DE6A52777EC7131144E42C4E87E32A02895C5AB4FE3971FFCB51743D959` | `PASSED` |

- **CycloneDX 1.5 SBOM:** [`docs/sbom.cdx.json`](sbom.cdx.json) (`version: 6`)
- **Provenance manifest:** [`docs/RELEASE_PROVENANCE_0.5.0b1.json`](RELEASE_PROVENANCE_0.5.0b1.json)
- **Verification on frozen source:**
  - `278` unit/integration/property/security tests (`277` passed, `0` failed, `1` documented Windows symlink skip)
  - Separate coverage: **`93.90%` statement** (`8,517/9,070`), **`86.40%` branch** (`3,373/3,904`), `butterfly/resolve.py` **`92.03%` stmt / `84.57%` branch**
  - Mutation score: **`106/106` (100.0%) KILLED**
  - 30-min sustained fuzzing: **`1,285,200` executions** across `408` rounds (`1,802.689s`, `6.42 MB` peak traced memory, `0` failures)

---

## Known Limitations

1. Dynamic dispatch (`obj[k]()`, `eval`, `import_module(var)`) stays explicitly unresolved and triggers `PARTIAL` rather than guessing edges.
2. JSDoc/comment/whitespace diffs and `.github/` CI YAML metadata edits are intentionally classified as non-semantic (`FRESH-IMMER-010`/`FRESH-JINJA-001` remediated in `0.5.0b1`).
3. Cryptographic artifact signatures (Sigstore/GPG) remain future work; SHA-256 digests, provenance JSON, SBOM, and SHA-pinned workflows are provided.
