# Butterfly `0.5.0b1` Launch Materials

All claims below reflect verified behavior and observed metrics on `butterfly-change-intelligence==0.5.0b1`.

---

## 1. GitHub Release Announcement Draft

### Title
`Butterfly 0.5.0b1 (Public Beta) — Local-First Software Change Intelligence`

### Body
We are releasing **Butterfly `0.5.0b1`** (`butterfly-change-intelligence`), the first public beta of our local-first CLI for semantic software change intelligence.

#### What Butterfly does
Given two Git snapshots (or working tree / staged changes), Butterfly builds a typed consequence graph across Python code, optional TypeScript/JavaScript modules, SQL schemas, OpenAPI JSON contracts, configuration keys, events, and multi-repository workspaces — then answers:
1. What changed **semantically** (not just textually)
2. Which functions, endpoints, schemas, workflows, and cross-repo consumers could be affected
3. What **evidence path** supports each finding
4. What remains **unknown** (`PARTIAL` status + explicit blocking limitation codes), instead of guessing

Zero third-party Python runtime dependencies (`dependencies = []`), zero network calls, and strict non-execution of analyzed repositories (Python `ast` + optional isolated non-executing Node `typescript@5.9.3` `CompilerHost`).

#### 2-Minute Quick Install
```bash
pip install "butterfly-change-intelligence==0.5.0b1"
butterfly --version

# Optional TypeScript / JavaScript support:
npm --prefix .butterfly-backends/ts install --ignore-scripts --no-save --no-audit --no-fund typescript@5.9.3
butterfly backend doctor typescript

# Inside your repository:
butterfly init
butterfly analyze --base origin/main --head HEAD
```

#### Verification Highlights (`0.5.0b1` frozen revision)
- **Test suite:** `278` tests (`277` passed, `1` documented Windows symlink skip), verified across Ubuntu, Windows, and macOS (Python `3.11` & `3.13`, plus local `3.14.3`)
- **Coverage:** **`93.90%` statement** (`8,517/9,070`), **`86.40%` branch** (`3,373/3,904`)
- **Mutation & Fuzzing:** **`106/106` (100.0%) KILLED** mutants; **`1,285,200` randomized fuzz executions** in `1,802.689s` (`0` failures, `6.42 MB` peak memory)
- **External holdouts:** `320` Py (`F1=0.9774`), `367` TS/JS (`F1=0.9632`, `0/67` unknown FPs), and `555` unseen holdout sites (`F1=0.9536`, `0/89` unknown FPs; untouched commit `semAcc=0.8534`, `0.8793` after barrel re-export & workflow YAML fixes)

#### Important Beta Notice & CI Rollout Guidance
- **Butterfly identifies *potential* consequences; it does not prove the absence of bugs, regressions, or test failures.**
- **Start in report-only CI mode first** (`continue-on-error: true`, without `--strict`) to review `PARTIAL` limitation codes on your codebase before enforcing `--strict` exit `4` gates.

#### Checksums & SBOM
- `butterfly_change_intelligence-0.5.0b1-py3-none-any.whl` SHA-256: `9999BB985FDA4D280547A097EA2B841C56586F3BBBD87D50741EF7E249D815CA`
- `butterfly_change_intelligence-0.5.0b1.tar.gz` SHA-256: `ACA93DE6A52777EC7131144E42C4E87E32A02895C5AB4FE3971FFCB51743D959`
- CycloneDX 1.5 SBOM: `docs/sbom.cdx.json`

---

## 2. Technical LinkedIn Launch Post Draft

Shipping **Butterfly `0.5.0b1`** — an open-source, local-first CLI for **software change intelligence** (Apache-2.0, zero Python runtime dependencies).

Code review diffs show changed lines, not blast radius. Removing a default parameter, dropping an OpenAPI field, or altering a barrel re-export in TypeScript can break downstream callers, database queries, event subscribers, or sibling services without appearing in the PR diff.

Butterfly models repositories as typed consequence graphs:
- **Strictly non-executing & offline:** Python `ast`, SQL/OpenAPI/config contract parsers, and an optional isolated Node `ts.CompilerHost` (`typescript@5.9.3`) with zero target-code execution and zero network telemetry.
- **Evidence-linked & deterministic:** Every impact finding carries its exact shortest graph path, resolution grade (`statically_resolved` vs `inferred`), and deterministic rule ID (`R1..R14`).
- **Honest about what it cannot see:** Dynamic dispatch, missing workspace repos, and unsupported languages force `PARTIAL` status (`--strict` exits `4`) rather than hallucinating dependencies (`0/89` false-positive claims on unseen dynamic sites).
- **Verified engineering rigor:** `278` tests across Linux/Windows/macOS, `93.90%` statement / `86.40%` branch coverage, `106/106` mutants killed, and `1.28M+` randomized fuzz executions over 30 minutes (`0` crashes).

Butterfly highlights *potential* consequences — it never proves code is bug-free. If you try it in CI, start in **report-only mode** first so teams can calibrate `PARTIAL` limitations cleanly.

Repo & quickstart: `<GitHub URL once public>`  
Feedback from beta testers is welcome! #StaticAnalysis #DeveloperTools #SoftwareEngineering #Python #TypeScript
