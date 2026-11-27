# Butterfly

**Small changes. Unseen consequences.**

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
- It does not infer types or resolve dynamic dispatch; those constructs are
  reported as unresolved.
- It does not analyse languages other than Python (0.1). Other code files are
  counted and force `PARTIAL`.
- It does not prove that unselected tests cannot fail.

## Installation

Requires Python 3.11+ (verified on 3.14) and Git on `PATH`. No third-party packages.

**Verified method — run from a checkout, no install step:**

```bash
cd /path/to/butterfly
python -m butterfly --version
python -m butterfly --path /path/to/your/repo status
```

`python -m butterfly` works from the repository root because the package sits in the
current directory. From another directory, either pass an absolute path to the
package checkout via `PYTHONPATH` or install it:

```bash
python -m pip install -e .        # requires setuptools in the target environment
butterfly --version               # entry point defined in pyproject.toml
```

The editable install is **not verified in the environment where this release was
built** (`setuptools` is not installed there and installing it needs network
access), so it is documented as an option, not as a verified installation path. No
wheel or binary distribution exists yet; see [Roadmap](docs/ROADMAP.md).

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
cd /d/Project/Butterfly   # back to the Butterfly checkout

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
| `graph` | export the graph (`--format dot|json`) |
| `coverage` | analysis coverage metrics |
| `tests` | test selection plan |
| `simulate` | hypothetical patch or symbol removal |
| `compare` | compare consequences of two patches |
| `policy` | re-evaluate policy (`check`) |
| `check` | analyse + policy, the CI entry point |
| `report` | re-render the last analysis |
| `cache` | `status` / `clear` |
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
| Python | supported (documented resolution rules) |
| SQL | documented subset (DDL/DML for schema and query dependencies) |
| OpenAPI | JSON only, documented subset |
| Configuration (`.env`, `.ini`, `.json`, `.toml`) | keys only, values never reported |
| Anything else | discovered, classified `unsupported`, counted, forces `PARTIAL` |

Full capability matrix, including what is *not* supported and why:
[docs/LANGUAGE_SUPPORT.md](docs/LANGUAGE_SUPPORT.md).

## Architecture

```
snapshots (fs | index | Git tree | overlay)
   → extraction (Python ast → facts)
   → resolution (namespaces, imports, calls, SQL, config, events, workflows)
   → graph (typed nodes/edges, snapshot-scoped, invariants enforced)
   → semantic diff (typed change set)
   → impact (per-category propagation + evidence paths)
   → uncertainty (limitations, status)  → policy (verdicts)  → report
```

Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md),
[docs/GRAPH_MODEL.md](docs/GRAPH_MODEL.md),
[docs/DOMAIN_MODEL.md](docs/DOMAIN_MODEL.md).

## CI integration

```yaml
- uses: actions/checkout@v4
  with: {fetch-depth: 0}          # merge-base comparison needs history
- run: pip install -e ./tools/butterfly
- run: butterfly check --base origin/${{ github.base_ref }} --head HEAD --strict --format sarif --output butterfly.sarif
- uses: github/codeql-action/upload-sarif@v3
  with: {sarif_file: butterfly.sarif}
```

Shallow clones: pass `--base` with a fetched ref, or run `git fetch --deepen`.
Missing base commits produce exit 2 with a message, never a silent empty analysis.
A sample workflow is in `.github/workflows/butterfly-pr.yml`.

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
(`python benchmarks/bench.py`):

| Workload | Result |
|---|---|
| Fixture analysis, cold cache (21 files, 96 nodes / 154 edges) | 0.560 s |
| Fixture analysis, warm cache | 0.344 s |
| Fixture analysis, no cache | 0.410 s |
| Reverse traversal, 100 000 nodes / 300 000 edges | 0.026 s |
| Reverse traversal, 100 000 nodes / 600 000 edges (dense) | 1.59 s |
| SCC, 100 000 nodes | 1.05–2.60 s |
| Peak memory, 100 000 nodes / 600 000 edges | 453 MB |

No medium-sized real repository was benchmarked in this release, and the
1 000 000-node configuration was not attempted (memory). Full method, hardware and
caveats: [docs/PERFORMANCE.md](docs/PERFORMANCE.md).

## Accuracy

Fixture-only, as of this release: 165 tests pass; all 24 assertions across seven
acceptance scenarios hold; 0 confirmed false positives and 0 confirmed false
negatives in the labelled fixtures; call resolution 61.9% (74.3% excluding calls on
locally-typed values) on the acceptance fixture.

**No real-repository precision/recall has been measured.** The evaluation harness,
ground-truth construction and gaps are documented in
[docs/evaluation/](docs/evaluation/), including registers of known false
negatives.

## Known limitations

1. **Python only.** A JavaScript or Go consumer of your API is invisible (and makes
   the analysis `PARTIAL`).
2. **No type inference.** Calls on parameters/locals are unresolved
   (`local_binding`, informational) — a service object passed as a parameter would
   be missed.
3. **Dynamic constructs block strict mode.** With `--strict`, any blocking
   limitation (dynamic SQL, dynamic dispatch, unsupported language, unresolved
   call) yields exit 4 — for *every* change, including comment-only ones. This is
   by design and it is uncomfortable in practice (DEF-0008).
4. **Contract depth.** OpenAPI `$ref` is not resolved; YAML is not parsed; the SQL
   dialect is a conservative subset.
5. **Module-level findings.** Container entities can appear as "affected"
   (DEF-0007).
6. **No mutation/fuzz campaign, no SBOM, Linux/macOS untested.** See
   [docs/engineering/RELEASE_GATES.md](docs/engineering/RELEASE_GATES.md).

## Roadmap

See [docs/ROADMAP.md](docs/ROADMAP.md). Next: scoped/allow-listable uncertainty
(DEF-0008), container filtering (DEF-0007), YAML/`$ref` depth, framework breadth,
then a second language, then a real-world corpus.

## Contributing

[docs/engineering/ENGINEERING_STANDARDS.md](docs/engineering/ENGINEERING_STANDARDS.md)
and [CONTRIBUTING.md](CONTRIBUTING.md). Tests first, evidence over adjectives.

## License

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
