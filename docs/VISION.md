# Vision

**Small changes. Unseen consequences.**

Butterfly is a local-first software change intelligence engine. It answers six
questions about a proposed change, in this order, because each one depends on the
answer before it:

1. What changed *semantically* (not textually)?
2. Which entities depend on the changed entities?
3. What direct and indirect consequences could follow?
4. What evidence supports each claimed consequence?
5. What is unknown, and why?
6. What should a human inspect, test or verify before merging?

## The problem

Review tooling answers "what does this diff say", not "what does this diff
mean". A one-line change to a default parameter, a dropped response field or a
renamed configuration key can be reviewed in seconds and break a consumer that
nobody in the review thread remembers. The information needed to judge the change
is spread across call sites, SQL statements, migrations, OpenAPI documents,
workflow descriptions and tests — and no single tool assembles it.

Diff viewers show text. Call-graph browsers show everything, which is the same as
showing nothing. Neither tells a reviewer which specific consequences are
*plausible for this change*, and neither is honest about what it could not see.

## The thesis

Change impact is a *typed graph reachability* problem with three hard
requirements that ordinary reachability lacks:

- **Typed propagation.** A removed required parameter, a removed response field,
  a dropped database column and a reformatted docstring must not share one
  generic severity. Propagation is defined per change category and per edge
  kind; containment edges never propagate.
- **Evidence or explicit ignorance.** Every consequence names the path, the
  source locations, the extraction method, the rule and the analyzer version
  that produced it. Everything that could not be resolved is reported as
  unresolved with a reason, never silently dropped.
- **Refusal to certify safety.** Absence of detected consequences is not proof of
  absence of consequences. Analysis status (`COMPLETE` / `PARTIAL`), coverage
  metrics and blocking limitations are part of the product output, and a strict
  policy mode refuses to pass a decision it cannot justify.

## What Butterfly will not do

- It will not execute the analysed repository (no imports, no test runs, no
  migrations) unless a future, explicitly authorised trusted mode exists.
- It will not upload source, secrets, Git metadata or results anywhere.
- It will not require an API key, a network or a cloud service for core
  functionality.
- It will not guess a call target to make the graph look denser.
- It will not print "no impact found" when the truth is "I could not see".
- It will not turn a static dependency into a claim that a test fails or that a
  customer is affected at runtime.

## Who it is for

- Reviewers of changes in services where Python application code, SQL, OpenAPI
  documents, configuration and workers are edited together.
- Maintainers who need a reviewable, machine-readable artefact (JSON/SARIF) to
  gate a merge, and a human-readable narrative to read in a terminal.
- Teams that cannot send their source to a SaaS analysis service.

## Differentiation we claim (and can demonstrate)

Butterfly joins four capabilities that are usually separate products:

- semantic (not textual) differencing of Python symbols,
- a typed consequence graph spanning code, HTTP contracts, SQL schema,
  configuration, events and declared business workflows,
- evidence-carrying consequence findings with resolution grades,
- first-class uncertainty with policy consequences (`UNKNOWN` is a verdict).

The claim is deliberately narrow: Butterfly is not the first change impact
analyser, not the first call graph tool and not the first schema breaking-change
detector. See `docs/research/COMPETITIVE_ANALYSIS.md` and
`docs/research/NOVELTY_AND_DIFFERENTIATION.md`.

## Milestones

| Milestone | Content | State |
|---|---|---|
| A | Python vertical slice: discovery, resolution, graph, semantic diff, impact, evidence, uncertainty, CLI | Implemented and verified |
| B | Incremental cache, API/SQL/config/event contracts, test selection, policy, structured reports | Implemented and verified |
| C | Counterfactual simulation, cross-layer paths, workflow declarations, evaluation lab | Implemented in part: simulation, cross-layer paths and workflows are verified; the evaluation lab holds a labelled fixture suite, not a public-repository corpus |
| D | Hardening, benchmarks, docs, release gates | Benchmarked and documented; cross-platform CI is prepared but only Windows has actually executed |
