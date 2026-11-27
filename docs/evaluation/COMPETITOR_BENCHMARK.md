# Competitor benchmark

## Headline

**No head-to-head accuracy or performance numbers are published**, because none
could be produced honestly in this environment:

- none of the surveyed competitors is installed;
- installing one would introduce an unverified third-party dependency into a
  correctness-first evaluation, and several (CodeQL, Semgrep, Sourcegraph) require
  a database build or an account;
- each competitor answers a different question (graph queries, pattern matching,
  spec compatibility, task skipping), so a single "accuracy" axis would be
  meaningless without a shared ground-truth corpus — which does not exist here
  (`METHODOLOGY.md` §6).

Any table with numbers in this file would be fabricated. There is none.

## Capability comparison (documentation-based)

The full matrix is in `docs/research/COMPETITIVE_ANALYSIS.md`. Summary of the axes
that matter for Butterfly's claim:

| Axis | Butterfly 0.1 | Best surveyed alternative |
|---|---|---|
| Multi-language depth | Python only | CodeQL / Trailmark / Semgrep (many languages) |
| Resolution precision | name binding, no types (61.9% call resolution on fixture) | rust-analyzer / Pyright / tsc (type-aware) |
| OpenAPI/protobuf compatibility | documented subset | oasdiff / Buf (complete, configurable rules) |
| Test selection | static plan with escalation, no execution | Ekstazi/STARTS (dynamic, measured) |
| Cross-layer consequence path to a workflow | **yes** | no surveyed tool composes all layers in one traversal |
| Evidence + uncertainty as a gate | **yes** (status, verdict, exit codes) | partial (Trailmark exposes unresolved calls; no policy verdict) |
| Counterfactual patch comparison | **yes** | none surveyed |

## What would be needed for a real comparison

1. A shared corpus: N public Python repositories, M changes each, with
   **human-annotated** consequence sets (files, symbols, endpoints, tables,
   workflows) and, ideally, the tests that actually failed in CI for each change.
2. Identical inputs: same commits, same repository state, same baseline
   definition (merge-base), no network.
3. A harness that runs each tool in its supported mode and normalises output to a
   common entity vocabulary — this is itself a research project, because the tools
   do not share an entity model (project vs file vs symbol vs target).
4. Reporting precision/recall **and** unknown rate, because a tool that reports
   "unknown" for 60% of changes is not comparable to one that guesses.

Until (1)–(3) exist, the defensible statement is: *Butterfly composes capabilities
that the surveyed tools provide separately, and is explicit about its limits.*
That is what the README claims.

## Performance comparison

Not attempted. Published performance figures for other tools are measured on
different hardware, different repository sizes and different definitions of
"analysis" (a CodeQL database build is not comparable to a 0.34 s warm run on a
21-file fixture). Comparing them would be a category error, so
`docs/PERFORMANCE.md` reports only Butterfly's own measurements, with the machine
and the dataset stated.

## Cost of being wrong (why this document exists)

A competitor benchmark with invented numbers would be the single most damaging
artefact in this repository: it would look like evidence, be quoted, and be
unfalsifiable. An empty benchmark with a clear methodology is less impressive and
strictly more useful.
