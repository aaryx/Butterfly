# ADR 0006: Container Consequences Deprioritization and Coverage Measurement

- **Status:** Accepted
- **Date:** 2026-11-27
- **Relates to:** `DEF-0007`, `DEF-0017`

## Context

1. **Container consequences (`DEF-0007`):** When a function or module changes,
   importing modules (`NodeKind.MODULE`) and repositories (`NodeKind.REPOSITORY`)
   are real dependents via `IMPORTS` edges. Previously, those container nodes
   could receive `Severity.MEDIUM` alongside concrete call sites and interleave
   into the top 12 headline findings shown in `render_human`.
2. **Coverage measurement (`DEF-0017`):** Standard-library `trace` misses
   already-imported module top-levels (`__init__.py`) and subprocess invocations
   (`__main__.py`), making `benchmarks/coverage.py` under-report true coverage.

## Decision

1. **Preserve container edges and findings, downgrade and sort last:**
   - Never drop `NodeKind.MODULE` / `NodeKind.REPOSITORY` findings or `IMPORTS`
     edges from `impact.findings`, `explain`, or `slice`.
   - Unless the container entity itself was removed (`entity_removed`), assign
     container findings `Severity.INFO` in `impact._severity()`.
   - Sort concrete callable, schema, contract, configuration, and workflow
     findings strictly ahead of container findings in `impact._prioritize()`,
     and record `summary["container_findings"]`.
2. **Dual coverage harness:**
   - Retain zero-dependency `benchmarks/coverage.py` (`trace`, with explicit
     `importlib.reload` for package top-levels).
   - Configure dev-only `coverage.py` branch+statement measurement inside `.venv`
     (`[tool.coverage.*]` in `pyproject.toml`) without adding runtime deps.

## Consequences

- Headline findings highlight concrete callers, contracts, endpoints, schemas,
  and workflows first while keeping all import provenance inspectable.
- Both stdlib statement coverage and dev-only branch+statement coverage can be
  reproduced independently.

