# Master plan

Task ids, priorities, owners (agent roles from the mission's operating model),
activated skills, files, acceptance criteria and status. Status vocabulary:
`NOT_STARTED`, `IN_PROGRESS`, `IMPLEMENTED`, `VERIFIED`, `BLOCKED`, `FAILED`,
`DEFERRED`. **IMPLEMENTED ≠ VERIFIED.**

## Phase 0 — environment and skills

| ID | Task | Owner | Status |
|---|---|---|---|
| P0-01 | Audit workspace, OS, shell, Git status, toolchain | Release engineer | VERIFIED (`TOOLCHAIN.md`) |
| P0-02 | Inventory skills, validate frontmatter, record duplicates | DX engineer | VERIFIED (`SKILL_INVENTORY.md`) |
| P0-03 | Verify vendor skill-discovery docs | Research | BLOCKED (B-03) |
| P0-04 | Skill routing + engineering standards + execution protocol | Architect | VERIFIED |
| P0-05 | Demonstrate skill use on a non-destructive task | QA | VERIFIED (see `PROGRESS.md` P0-05) |
| P0-06 | Create custom skills for genuine gaps | Architect | VERIFIED (3 skills) |

## Phase 1 — research

| ID | Task | Status |
|---|---|---|
| P1-01 | Prior art: Trailmark, SCIP, SCIP consumers, oasdiff, Buf | VERIFIED |
| P1-02 | Competitive capability matrix | VERIFIED |
| P1-03 | Academic grounding (CIA, slicing, call graphs, RTS, incremental) | VERIFIED |
| P1-04 | Algorithm evaluation | VERIFIED |
| P1-05 | Technology selection + rejected stack items | VERIFIED |
| P1-06 | Novelty statement with falsification conditions | VERIFIED |

## Phase 2 — specification

| ID | Task | Status |
|---|---|---|
| P2-01 | VISION, PRODUCT_SPECIFICATION | VERIFIED |
| P2-02 | ARCHITECTURE, DOMAIN_MODEL, GRAPH_MODEL | VERIFIED |
| P2-03 | CLI_SPECIFICATION, ANALYSIS_CONTRACT, LANGUAGE_SUPPORT | VERIFIED |
| P2-04 | THREAT_MODEL, POLICY_RULES, ROADMAP | VERIFIED |
| P2-05 | ADRs 0001–0005 | VERIFIED |

## Phase 3–8 — engine (Milestone A)

| ID | Task | Owner | Status |
|---|---|---|---|
| P4-01 | Discovery: roots, ignore rules, classification, hashing, caps | Static analysis | VERIFIED |
| P4-02 | Snapshots: fs / index / committed tree / overlay | Static analysis | VERIFIED |
| P5-01 | Python extraction (`ast` → FileFacts) | Static analysis | VERIFIED |
| P5-02 | Resolution rules (imports, aliases, chains, bases) | Static analysis | VERIFIED |
| P5-03 | Unresolved ledger with categories and blocking flags | Static analysis | VERIFIED |
| P6-01 | Graph model + invariants (dedupe, integrity, determinism) | Graph engineer | VERIFIED |
| P6-02 | Algorithms: BFS, reverse BFS, Tarjan, cycles, paths, DOT | Graph engineer | VERIFIED |
| P6-03 | Oracle comparison on random graphs | QA | VERIFIED |
| P7-01 | Git plumbing (read-only, fixed argv, ref validation) | Platform | VERIFIED |
| P7-02 | Semantic diff categories, non-semantic classification | Static analysis | VERIFIED |
| P8-01 | Typed propagation rules R1–R12 | Graph engineer | VERIFIED |
| P8-02 | Dedup + deterministic ordering + evidence paths | Graph engineer | VERIFIED |
| P8-03 | Budgets and truncation reporting | Graph engineer | VERIFIED |

## Phase 9–14 — evidence, uncertainty, contracts, tests, simulation, policy

| ID | Task | Status |
|---|---|---|
| P9-01 | Evidence model (path, locations, grades, rule, versions) | VERIFIED |
| P9-02 | `explain` from persisted analysis | VERIFIED |
| P10-01 | Limitation codes, blocking/info, `PARTIAL` status | VERIFIED |
| P10-02 | Coverage metrics with honest denominators | VERIFIED |
| P11-01 | OpenAPI subset (JSON, operations, required fields) | VERIFIED (subset) |
| P11-02 | SQL subset (DDL/DML → tables/columns) | VERIFIED (subset) |
| P11-03 | Configuration keys (declaration vs reference) | VERIFIED |
| P11-04 | Events (literal publish/subscribe) | VERIFIED |
| P11-05 | Declared workflows + unresolved members | VERIFIED |
| P12-01 | Test selection plan + escalation triggers | VERIFIED |
| P13-01 | Patch simulation (in-memory overlay) | VERIFIED |
| P13-02 | Symbol-removal simulation | VERIFIED |
| P13-03 | Patch comparison (`compare`) | VERIFIED |
| P14-01 | Six policy rule types + verdicts | VERIFIED |
| P14-02 | Exit-code contract (0/1/2/3/4) | VERIFIED |
| P14-03 | Strict mode cannot pass partial analysis | VERIFIED |

## Phase 15–24 — engineering

| ID | Task | Status |
|---|---|---|
| P15-01 | SQLite fact cache keyed by content hash | VERIFIED |
| P15-02 | Cache clearing scoped to owned data | VERIFIED |
| P15-03 | Incremental == full rebuild invariant | VERIFIED |
| P16-01 | Full CLI surface + help text | VERIFIED |
| P16-02 | Human report readability, NO_COLOR, no ANSI in machine output | VERIFIED |
| P17-01 | Adversarial fixtures (paths, encodings, cycles, corruption) | VERIFIED |
| P17-02 | Property-based tests (oracle, determinism, edit sequences) | VERIFIED |
| P17-03 | Mutation testing campaign | NOT_EXECUTED (no tool; BLOCKER B-02) |
| P17-04 | Fuzzing campaign | NOT_EXECUTED (no tool; BLOCKER B-02) |
| P18-01 | Threat model + mitigations | VERIFIED |
| P18-02 | Security tests (no exec, Git safety, containment, secrets) | VERIFIED |
| P18-03 | Dependency audit / SBOM | NOT_EXECUTED (no tool; zero runtime deps) |
| P19-01 | Benchmark harness + measured numbers | VERIFIED |
| P19-02 | 1M-node benchmark | NOT_EXECUTED (memory; documented) |
| P20-01 | Evaluation lab on labelled fixtures | VERIFIED |
| P20-02 | Real-repository corpus + precision/recall | NOT_STARTED (annotation effort) |
| P23-01 | CI workflows (win/linux/mac + PR sample) | IMPLEMENTED, NOT VERIFIED |
| P24-01 | README, CONTRIBUTING, SECURITY, CHANGELOG, docs | VERIFIED |

## Phase 25–26 — review and release

| ID | Task | Status |
|---|---|---|
| P25-01 | Reviewer A — static analysis correctness pass | VERIFIED (sequential, recorded) |
| P25-02 | Reviewer B — graph correctness pass | VERIFIED |
| P25-03 | Reviewer C — "Rust engineering" adapted to Python engineering | VERIFIED |
| P25-04 | Reviewer D — security pass | VERIFIED |
| P25-05 | Reviewer E — reliability pass | VERIFIED |
| P25-06 | Reviewer F — developer experience pass | VERIFIED |
| P25-07 | Reviewer G — research/evaluation pass | VERIFIED |
| P26-01 | Release gates executed against final tree | VERIFIED where tooling exists; see `RELEASE_GATES.md` |
| P26-02 | Engineering excellence report | VERIFIED |

## Critical path notes

- Every engine task is gated on P6-03 (graph oracle) and P15-03 (incremental
  equivalence); both are green.
- Documentation tasks are gated on the implementation status being true at the time
  of writing; the PROGRESS log records the commands behind each claim.
