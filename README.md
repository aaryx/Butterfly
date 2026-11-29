# Butterfly

**Small changes. Unseen consequences.**

[![PyPI](https://img.shields.io/pypi/v/butterfly-change-intelligence?label=pypi&color=blue)](https://pypi.org/project/butterfly-change-intelligence/)
[![Python](https://img.shields.io/pypi/pyversions/butterfly-change-intelligence?label=python)](https://pypi.org/project/butterfly-change-intelligence/)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

Butterfly is a local-first software change intelligence CLI. It answers, for a
proposed change:

1. what changed **semantically** (not textually),
2. which entities depend on it,
3. what direct and indirect consequences could follow,
4. what **evidence** supports each consequence,
5. what is **unknown**, and why,
6. what a reviewer should inspect, test or verify before merging.

It is a Python analysis engine with **zero runtime dependencies**, no network
access, and no code execution. It reports what it cannot see instead of guessing.

> [!IMPORTANT]
> **Scope & Safety Notice (`0.5.0b2` Public Beta)**
> - **Butterfly identifies *potential* consequences; it does not prove the absence of bugs, regressions, or runtime failures.**
> - A `PASS` verdict or an empty test list never guarantees a change is safe. Unanalyzed languages, dynamic dispatch, and missing repositories always report `PARTIAL` rather than guessing.
> - **Recommended rollout:** Run Butterfly in **report-only CI mode first** (`butterfly check` without `--strict`, `continue-on-error: true` or artifact-only PR summaries) to calibrate limitations before enforcing blocking `--strict` gates.

```
BUTTERFLY
Software Change Intelligence

Comparison: main -> HEAD
Analysis status: PARTIAL

Change: signature_changed  app.services.payments.process_payment
HIGH  app.services.orders.create_order
  path: app.services.orders.create_order -calls-> app.services.payments.process_payment
  evidence: app/services/orders.py:12 (statically resolved)
  consequence: confirmed_dependency

UNKNOWN  Dynamic API consumer
  app.clients.checkout_client.submit_checkout_dynamic cannot be linked:
  request URL is not a string literal.

Policy verdict: WARN
Next action: review unresolved dependencies, then run the selected tests.
```

(The text above is the shape of the human report; the true output on the bundled
fixture is in [Quick start](#quick-start).)

## The problem it solves

Review shows a diff. A one-line change to a default parameter, a dropped response
field or a renamed configuration key can break a consumer nobody in the thread
remembers. The information needed to judge the change is spread across call sites,
SQL, migrations, OpenAPI documents, configuration, events, workers and tests.

Butterfly assembles that information into a typed consequence graph, propagates the
change along only the relationships that matter for *that kind* of change, and
attaches evidence to every claim.

## What Butterfly does

- Parses Python with the standard library `ast` (no execution, no imports).
- Resolves modules, imports, aliases, classes, inheritance and calls using
  documented rules, and records everything it cannot resolve.
- Builds a typed graph of code **plus** endpoints, database tables and columns,
  configuration keys, events and declared business workflows.
- Compares two Git snapshots semantically: added/removed/changed functions, changed
  signatures, removed columns, removed response fields, removed configuration
  declarations, non-semantic (formatting/docstring) edits.
- Propagates consequences with per-change-type rules and bounded traversal.
- Attaches evidence: the edge path, source locations, resolution grade, rule id.
- Reports uncertainty as a first-class status (`COMPLETE` / `PARTIAL`), with blocking
  limitation codes.
- Evaluates a separate policy layer (`PASS` / `WARN` / `FAIL` / `UNKNOWN`) with
  documented exit codes.
- Plans affected tests — without running them — and escalates to "full suite
  required" when the evidence is insufficient.
- Imports bounded OpenTelemetry, coverage (`coverage-json`, `lcov`, `istanbul`), and
  service dependency telemetry (`butterfly evidence`), fusing verified non-stale
  evidence cleanly without inflating static confidence.
- Federates multi-repository workspaces (`.butterfly-workspace.json`, `butterfly workspace`)
  across Python and TypeScript services, OpenAPI endpoints, event topics, and SDK manifests.
- Enforces declarative architectural layers, isolation, and cycle rules with baseline
  diffing (`butterfly architecture`), plus bounded Git history trends (`butterfly history`,
  `butterfly evolution`).
- Simulates a patch or a symbol removal in memory, without touching the working
  tree, and can compare two candidate patches.
- Emits human, JSON, Markdown and SARIF reports deterministically.

## What Butterfly does **not** do

- It does not execute the analysed repository: no imports, no test runs, no
  migrations.
- It does not send source, secrets, Git metadata or results anywhere. No telemetry,
  no API key, no network.
- It does not claim a change is safe. A policy `PASS` means "the configured rules
  were satisfied".
- It does not infer arbitrary runtime types or resolve dynamic dispatch; dynamic
  constructs stay explicitly unresolved.
- Languages outside Python, TypeScript/JavaScript (via optional non-executing Compiler API backend),
  SQL, OpenAPI JSON, and supported config formats are counted as `unsupported` and force `PARTIAL`.
- It does not prove that unselected tests cannot fail.

## Installation (2-Minute Setup)

Requires **Python 3.11+** and **Git** on `PATH`. Zero third-party Python runtime dependencies (`dependencies = []` in `pyproject.toml`).

Published on PyPI as [`butterfly-change-intelligence`](https://pypi.org/project/butterfly-change-intelligence/)
(Trusted Publishing, no API tokens). `0.5.0b2` is a **beta**, so pip needs `--pre`
or an exact pin:

```bash
# Option A: Install from PyPI (beta)
python -m pip install --pre "butterfly-change-intelligence==0.5.0b2"
butterfly --version
butterfly init

# Option A2: Install the reviewed wheel/sdist from the GitHub release
python -m pip install "https://github.com/aaryx/Butterfly/releases/download/v0.5.0b2/butterfly_change_intelligence-0.5.0b2-py3-none-any.whl"

# Option A3: Install from a checkout (editable)
pip install -e .

# Option B: Optional TypeScript / JavaScript backend (isolated Node host, non-executing)
npm --prefix .butterfly-backends/ts install --ignore-scripts --no-save --no-audit --no-fund typescript@5.9.3
butterfly backend doctor typescript

# Option C: Run directly from checkout without install
cd /path/to/butterfly
python -m butterfly --version
python -m butterfly --path /path/to/your/repo status
```

### Compatibility Matrix

| Component | Supported / Minimum | Verified Environments | Notes |
|---|---|---|---|
| **Python** | `>= 3.11` | `3.11`, `3.13` (Ubuntu, Windows, macOS CI); `3.14.3` (Windows 11 local) | Pure Python stdlib core; `0` third-party PyPI runtime dependencies |
| **OS** | Linux, Windows, macOS | GitHub Actions `ubuntu-latest`, `windows-latest`, `macos-latest` | Tested with `core.autocrlf` variations; Windows symlink test skips cleanly |
| **Node / TS (Optional)** | Node LTS + `typescript@5.9.3` | Node `v24.14.1` + `typescript@5.9.3` (local); `typescript@5.9.3` across all CI OSes | Only needed for `.ts`/`.tsx`/`.js`/`.jsx` analysis; degrades explicitly to `PARTIAL` if absent |
| **Git** | Modern Git CLI (`cat-file --batch`) | Standard Ubuntu/macOS/Windows Git | Strictly read-only plumbing; hooks, fsmonitor, and diff drivers disabled |

Build and distribution artifacts (wheel + sdist) are validated via `python -m build --no-isolation` and `twine check dist/*`.

## Quick start

Run these from the repository root. The bundled fixture is **not** a Git repository,
so the read-only commands work in place and the comparison commands need a
two-commit copy:

```bash
# 1. Inspect the bundled fixture in place
python -m butterfly --path fixtures/butterfly-commerce-lab index
python -m butterfly --path fixtures/butterfly-commerce-lab status
python -m butterfly --path fixtures/butterfly-commerce-lab coverage

# 2. Make a two-commit copy and analyse a real change
cp -r fixtures/butterfly-commerce-lab /tmp/butterfly-lab
cd /tmp/butterfly-lab
git init -q && git add -A && git -c user.email=dev@example.com -c user.name=dev commit -qm base
sed -i 's/def process_payment(order_id, amount/def process_payment(order_id/' app/services/payments.py
git add -A && git -c user.email=dev@example.com -c user.name=dev commit -qm 'drop amount parameter'
cd -   # back to the Butterfly checkout

python -m butterfly --path /tmp/butterfly-lab init
python -m butterfly --path /tmp/butterfly-lab analyze --base HEAD~1 --head HEAD
python -m butterfly --path /tmp/butterfly-lab explain IMPACT-0001
python -m butterfly --path /tmp/butterfly-lab tests --base HEAD~1 --head HEAD
python -m butterfly --path /tmp/butterfly-lab check --base HEAD~1 --head HEAD --strict  # exit 4
```

On that copy, `analyze` reports `status: PARTIAL` (the fixture contains a dynamic SQL
statement and a dynamic API consumer), `check --strict` therefore exits 4, and
`analyze` without `--strict` lists the affected callers, endpoint, workflows and
tests.

To try it on your own repository:

```bash
cd /path/to/your/repo
python -m butterfly init
python -m butterfly analyze --base origin/main --head HEAD
python -m butterfly tests  --base origin/main --head HEAD
python -m butterfly check  --base origin/main --head HEAD --strict
```

### Commands

| Command | Purpose |
|---|---|
| `init` | create configuration, policy, workflow manifests |
| `doctor` | check Python, Git, config, policy, cache, index |
| `index` | analyse the working tree and store the graph |
| `status` | index/cache/last-analysis state (read-only) |
| `analyze` | analyse a change and report consequences |
| `diff` | semantic changes only |
| `impact` | dependents of a symbol or file |
| `explain` | explain one finding from the last analysis |
| `slice` | export a bounded, secret-redacted evidence slice for one finding |
| `graph` | export the graph (`--format dot|json`) |
| `coverage` | analysis coverage metrics |
| `tests` | test selection plan |
| `simulate` | hypothetical patch or symbol removal |
| `compare` | compare consequences of two patches |
| `policy` | re-evaluate policy (`check`, supports `--strict-warn`) |
| `check` | analyse + policy, the CI entry point |
| `report` | re-render the last analysis |
| `cache` | `status` / `clear` |
| `backend` | inspect optional adapter backend readiness (`doctor` / `status`) |
| `evidence` | import, validate, list, inspect, status, and clear runtime telemetry/coverage |
| `workspace` | multi-repository federation (`init`, `validate`, `status`, `index`, `analyze`, `graph`) |
| `architecture` | architectural layer/isolation/cycle governance (`check`, `diff`, `explain`, `cycles`, `report`) |
| `history` | bounded Git entity change timeline |
| `evolution` | structural deltas & co-change correlations across commits |
| `version` | versions and schema versions |

Full contract: [docs/CLI_SPECIFICATION.md](docs/CLI_SPECIFICATION.md).

### Exit codes

| Code | Meaning |
|---|---|
| 0 | success, policy satisfied |
| 1 | policy violation (`FAIL`) |
| 2 | invalid invocation or configuration |
| 3 | internal or operational failure |
| 4 | incomplete analysis prevents the decision (`UNKNOWN` with `--strict`/`--require-complete`) |

## Example: a removed parameter

Fixture `signature-change` removes a required parameter from
`app.services.payments.process_payment`. Actual measured output (`--format json`,
summarised):

```json
{
  "status": "PARTIAL",
  "change_set": {"changes": [
    {"category": "signature_changed",
     "qualname": "app.services.payments.process_payment"},
    {"category": "body_changed",
     "qualname": "app.services.payments.process_payment"}]},
  "impact": {"summary": {
    "findings": 7, "high_severity": 4,
    "affected_workflows": ["checkout", "payment-settlement"]}},
  "tests": {"selected": [
    "tests.test_payments.test_process_payment_records_amount",
    "tests.test_order_creation..."]}
}
```

Each finding carries its path, e.g.
`app.services.orders.create_order -calls-> process_payment`, with the location of
the call site and `resolution: resolved`. `butterfly explain IMPACT-0001` prints the
same evidence in prose derived from the structured data — no language model is
involved.

## Supported languages

| Language | Status |
|---|---|
| Python | supported (stdlib `ast`, `ADAPTER_VERSION = 0.5.1`) |
| TypeScript / JavaScript | supported via optional isolated Node Compiler API host (`typescript@5.9.3`, zero target execution; missing backend degrades cleanly to `PARTIAL`) |
| SQL | documented subset (DDL/DML for schema and query dependencies) |
| OpenAPI | JSON only, documented subset (YAML emits explicit limitation note) |
| Configuration (`.env`, `.ini`, `.json`, `.toml`) | keys only, secret values redacted |
| Anything else | discovered, classified `unsupported`, counted, forces `PARTIAL` |

Full capability matrix, including what is *not* supported and why:
[docs/LANGUAGE_SUPPORT.md](docs/LANGUAGE_SUPPORT.md).

## Architecture

```mermaid
flowchart LR
    S["Read-Only Snapshots (fs | Git index | git cat-file | overlay)"] --> E["Non-Executing Extractors (Python AST | Isolated TS CompilerHost | SQL/OpenAPI/Config)"]
    E --> R["Deterministic Resolver & Unresolved Ledger"]
    R --> G["Typed Consequence Graph (16 node kinds, 15 edge kinds)"]
    G --> SD["Semantic Git Diff"]
    SD --> IP["Per-Rule Consequence Propagation + Evidence Paths"]
    E --> U["Uncertainty Tracker (COMPLETE / PARTIAL)"]
    G --> IP
    U --> P["Policy Engine & Test Selection Plan"]
    IP --> P
    P --> OUT["Human / JSON / Markdown / SARIF + Bounded Evidence Slices"]
```

Butterfly separates **graph/evidence truth**, **analysis completeness (`COMPLETE` / `PARTIAL`)**, and **policy verdicts (`PASS` / `WARN` / `FAIL` / `UNKNOWN`)**. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md),
[docs/GRAPH_MODEL.md](docs/GRAPH_MODEL.md), and [docs/DOMAIN_MODEL.md](docs/DOMAIN_MODEL.md).

## CI integration

Start with **report-only CI integration** (non-blocking PR artifacts / SARIF) so teams can inspect `PARTIAL` limitation codes and unresolved dynamic sites before enabling `--strict`:

```yaml
- uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4.4.0
  with: {fetch-depth: 0}          # merge-base comparison needs history
- run: pip install "butterfly-change-intelligence==0.5.0b2"
- name: Report-only consequence check (recommended starting point)
  continue-on-error: true
  run: butterfly check --base origin/${{ github.base_ref }} --head HEAD --format sarif --output butterfly.sarif
```

Once your codebase boundaries are clean, add `--strict` to fail builds (exit `4`) when `status == PARTIAL`.
Shallow clones: pass `--base` with a fetched ref, or run `git fetch --deepen`.
Missing base commits produce exit 2 with a message, never a silent empty analysis.
A ready-to-copy sample workflow is in `.github/workflows/butterfly-pr.yml`.

## Security and privacy

- No network I/O during analysis; no telemetry; no API key.
- No repository code is executed, imported or tested.
- Git is used read-only with a fixed argument template; hooks, fsmonitor and
  external diff drivers are disabled.
- Paths are validated against the analysis root; escapes are refused.
- Reports contain paths, line numbers, identifiers and verdicts — never source
  excerpts or configuration values.
- Caches contain analysis facts (identifiers, hashes, locations) and can be deleted
  at any time.

Limitations are enumerated in [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md) §4
(residual risks) and reported in [SECURITY.md](SECURITY.md).

## Performance

Measured on Windows 11, AMD Ryzen-class 12-thread CPU, CPython 3.14.3
(`benchmarks/bench.py` and `benchmarks/scale_1m.py`):

| Workload | Result |
|---|---|
| Fixture analysis, cold cache / warm cache / no cache | see [docs/PERFORMANCE.md](docs/PERFORMANCE.md) |
| 1,000,000-node chain build + reverse BFS + Tarjan SCC (`scale_1m.py`) | 28.235 s build, 0.00029 s BFS, 5.455 s SCC, 763.5 MB peak traced memory |
| Memory retention over 8 repeated multi-repo workspace/evidence runs | < 8 MB retained growth, < 64 MB peak (`tests/test_performance_retention.py`) |

Full method, hardware, and synthetic 50k/100k shape numbers: [docs/PERFORMANCE.md](docs/PERFORMANCE.md).

## Accuracy

Empirical call-site & commit evaluation across three frozen SHA-256 corpora
(`benchmarks/eval_external.py`, `benchmarks/eval_ts_external.py`, `benchmarks/eval_fresh.py`):

- **External Python (`requests`, `click`, `httpx`, `flask`, `fastapi` — 320 sites, 52 commits):** overall F1 `0.9774` (`held_out P=1.0000, R=0.9875, F1=0.9937`, `0/34` unknown FPs), commit `semAcc=0.9808`.
- **External TypeScript/JS (`zod`, `commander`, `got`, `hono` — 367 sites, 51 commits):** overall `P=0.9664, R=0.9600, F1=0.9632`, `held_out F1=0.9600` (`0/67` unknown FPs), commit `semAcc=0.9804` (`held_out=1.0000`, `0` parse errors across 1,217 files).
- **Fresh Unseen Holdout (`jinja`, `anyio`, `ky`, `ufo`, `immer`, `ofetch`, `marked` — 555 sites, 116 commits):** overall `P=0.9661, R=0.9415, F1=0.9536`, **`0/89` unknown FPs** (`immer`/`ky`/`marked` `1.0000` F1); untouched baseline commits `semAcc=0.8534` (`evPath=1.0000`, `0` parse errors), rising to `semAcc=0.8793` (`noop=21/27`, `fileR=0.8365`) after general TypeScript barrel-export and `.github/` workflow fixes.

## Known limitations

1. **Dynamic dispatch & dynamic imports stay unresolved.** Butterfly refuses to guess dynamic calls (`obj[k]()`, `import_module(var)`), which keeps precision high (`0` unknown FPs on 190 unseen dynamic sites across all three corpora) while flagging incomplete visibility as `PARTIAL`.
2. **Comment/JSDoc edits & out-of-root paths.** Butterfly intentionally classifies comment-only, formatting-only, and JSDoc-only edits as semantically neutral; CI/GitHub workflow metadata under `.github/` is excluded from runtime `CONFIG_KEY` extraction.
3. **Contract & schema depth.** OpenAPI `$ref` external chains and YAML OpenAPI bodies remain out of scope (YAML contracts emit an explicit note); SQL parses a conservative DDL/DML subset.
4. **Scoped vs repo completeness.** `--strict` enforces repo-wide completeness (exits `4` if any unresolved item exists); PR workflows can use `--scope change --require-complete` while keeping global `PARTIAL` visible.
5. **Artifact verification status.** SHA-256 checksums, CycloneDX 1.5 SBOM (`docs/sbom.cdx.json`), and a release provenance manifest are produced; cryptographic artifact signatures (Sigstore/GPG) remain future work. See [docs/engineering/RELEASE_GATES.md](docs/engineering/RELEASE_GATES.md).

## Roadmap

See [docs/ROADMAP.md](docs/ROADMAP.md). Next: expanded schema migrations (Protobuf/GraphQL), OpenAPI external `$ref` and YAML support, plus deeper framework/container filtering controls.

## Contributing

[docs/engineering/ENGINEERING_STANDARDS.md](docs/engineering/ENGINEERING_STANDARDS.md)
and [CONTRIBUTING.md](CONTRIBUTING.md). Tests first, evidence over adjectives.

## License

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
