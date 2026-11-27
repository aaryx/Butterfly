# Performance

All numbers below were produced by `benchmarks/bench.py` on the machine that hosts
this run. They are single-machine measurements, not projections. Re-run with:

```bash
python benchmarks/bench.py                 # markdown table
python benchmarks/bench.py --json          # machine-readable
python benchmarks/bench.py --sizes 1000 10000 --shapes chain sparse
```

## Environment

| Item | Value |
|---|---|
| OS | Windows 11 (10.0.26300) |
| CPU | AMD64 Family 25 Model 80 (AuthenticAMD), 12 logical processors |
| Runtime | CPython 3.14.3 |
| Toolchain | Git 2.56, no Rust (ADR 0001) |
| Build profile | interpreted, no bytecode optimisation beyond default |
| Analyzer version | butterfly 0.1.0, adapter `python@0.1.0` |
| Cache | `.butterfly/cache.sqlite3` (facts only) |
| Threads | single-threaded |

## Synthetic graphs (graph engine only)

`reverse BFS` = reverse traversal over dependency edges with `max_depth = 12`,
`max_nodes = size`, measured as the median of 3 runs. `SCC` = iterative Tarjan.
Memory is Python peak from `tracemalloc` during construction / during traversal.

| shape | nodes | edges | build s | reverse BFS s | SCC s | has_cycle s | DOT s | build peak MB | BFS peak MB |
|---|---|---|---|---|---|---|---|---|---|
| chain | 1 000 | 999 | 0.029 | 0.0000 | 0.010 | 0.008 | 0.008 | 1.4 | 0.0 |
| fanout | 1 000 | 999 | 0.022 | 0.0019 | 0.007 | 0.008 | 0.007 | 1.3 | 0.2 |
| cycle | 1 000 | 1 000 | 0.023 | 0.0000 | 0.007 | 0.005 | 0.008 | 1.4 | 0.0 |
| sparse | 1 000 | 2 994 | 0.041 | 0.0033 | 0.007 | 0.006 | 0.014 | 2.5 | 0.2 |
| dense | 1 000 | 5 996 | 0.092 | 0.0094 | 0.016 | 0.013 | 0.023 | 4.4 | 0.2 |
| chain | 10 000 | 9 999 | 0.327 | 0.0000 | 0.116 | 0.114 | 0.086 | 13.6 | 0.0 |
| fanout | 10 000 | 9 999 | 0.297 | 0.0396 | 0.102 | 0.095 | 0.083 | 13.3 | 2.5 |
| cycle | 10 000 | 10 000 | 0.297 | 0.0000 | 0.074 | 0.076 | 0.084 | 13.6 | 0.0 |
| sparse | 10 000 | 29 994 | 0.594 | 0.0245 | 0.107 | 0.115 | 0.158 | 25.7 | 0.9 |
| dense | 10 000 | 59 996 | 1.067 | 0.0974 | 0.190 | 0.160 | 0.303 | 44.4 | 2.2 |
| chain | 100 000 | 99 999 | 3.367 | 0.0000 | 1.539 | 1.380 | 0.907 | 144.7 | 0.0 |
| fanout | 100 000 | 99 999 | 3.130 | 0.5380 | 1.207 | 1.117 | 0.903 | 140.8 | 28.6 |
| cycle | 100 000 | 100 000 | 3.435 | 0.0000 | 1.047 | 0.924 | 0.921 | 144.7 | 0.0 |
| sparse | 100 000 | 299 994 | 6.181 | 0.0264 | 1.463 | 1.312 | 1.719 | 264.8 | 0.9 |
| dense | 100 000 | 599 996 | 12.195 | 1.5895 | 2.596 | 2.849 | 3.481 | 453.0 | 26.0 |

Observations that the numbers actually support:

1. Traversal is bounded by the budget, not by graph size: a 100 000-node chain
   answers in < 1 ms because depth 12 truncates it (and reports truncation).
2. The worst measured case is a dense 600 k-edge graph with a fan-out traversal
   reaching the node budget: 1.59 s.
3. Build cost is dominated by Python object allocation (453 MB peak for 100 k nodes
   / 600 k edges). This is the interpreter's cost, not an algorithmic one.
4. SCC and cycle detection scale linearly and stay under 3 s at 100 k nodes.

### What was not measured, and why

- **1 000 000 nodes.** Peak memory extrapolates to roughly 4–5 GB for a dense
  million-node graph in CPython. That would have exhausted the machine mid-run and
  produced no trustworthy number, so it was not attempted. It is recorded as a
  missing measurement, not estimated.
- **Parallelism.** Analysis is single-threaded; no concurrency was added because
  no measurement justified it and the mission forbids complexity without measured
  benefit.

## Full pipeline (`fixtures/butterfly-commerce-lab`, 21 analysed files / 19 Python)

Two-commit history, the second commit removes a required parameter from
`app.services.payments.process_payment`.

| Measurement | Value |
|---|---|
| cold analyze (empty cache) | 0.560 s |
| warm analyze (median of 3) | 0.344 s |
| analyze without cache (median of 3) | 0.410 s |
| `index` | 0.055 s |
| `simulate --remove-symbol` | 0.090 s |
| graph size | 96 nodes / 154 edges |
| findings for the measured change | 7 |
| JSON report size | 26 910 bytes |

Interpretation:

- The cache saves ~0.07 s (≈20%) on a 21-file repository; that is a real but
  modest win at this scale, and it is not presented as more. The cache exists for
  its *correctness* property (ADR 0003), not for benchmark glory.
- Warm analysis of a small repository is not sub-100 ms. The mission's aspirational
  target was "subsecond warm impact queries on representative medium-sized
  repositories"; the measured pipeline is subsecond on this fixture, and no
  medium-sized public repository was analysed under a reproducible harness in this
  run. That target is therefore **partially demonstrated on a small fixture only**.

## Reproducibility notes

- Benchmark graphs are deterministic (no RNG), so repeated runs are comparable.
- Git commits inside the pipeline benchmark use fixed author/committer identities
  and are created in a temporary directory that is deleted afterwards.
- Timings include interpreter warm-up only implicitly; each measurement is the
  minimum or median of several runs, stated per row.
- Wall-clock numbers on a busy workstation vary by ±10–20%; treat differences below
  that as noise.

## Budgets derived from this baseline

| Budget | Value | Rationale |
|---|---|---|
| warm fixture analysis | < 1 s | measured 0.344 s, 3× headroom |
| reverse BFS per changed entity | < 2 s at 100 k nodes | measured worst case 1.59 s |
| SCC / cycle at 100 k nodes | < 5 s | measured max 2.85 s |
| peak memory, 100 k nodes / 600 k edges | < 600 MB | measured 453 MB |
| report generation | < 100 ms for 1 000 findings | not separately measured; report rendering is O(findings) with no graph access |

The last row is a design statement, not a measurement, and is labelled as such.

---

## Phase 6 Profiling, Cache Hardening and Optimization (2026-11-27)

### Measured before/after optimization

1. **`cProfile` bottleneck remediation (`butterfly/resolve.py`)**: `_candidates(name)` previously performed a linear `O(|nodes|)` scan across `self._by_qualname` at every unresolved reference site (1,163 calls = `3.282 s` inside `_candidates` on a 68-file self-host snapshot). Indexing `self._by_short_name` during symbol creation reduced `_candidates` to `O(1)` lookup and dropped 68-file `build_graph` wall time from `12.510 s` (profiled) / `1.2e7` calls to **`4.375 s`** (`17.9 MB` peak memory via `tracemalloc`) with bit-identical graph output.
2. **Cache equivalence & batching (`butterfly/store.py`, `butterfly/engine.py`)**:
   - Restored `all_exports`, `scope_bindings`, `class_attributes`, and `router_prefixes` inside `facts_from_dict()` so incremental cached builds preserve Phase 2 resolution semantics (`incremental == full rebuild`).
   - Added `FactCache.begin_batch()` / `commit_batch()` so multi-file cold indexing commits once per build instead of once per file.
3. **Updated Commerce Lab pipeline (`benchmarks/bench.py`, after Phase 6 edits)**:
   - Cold analyze: `0.533 s` | Warm analyze (median of 3): `0.442 s` | Uncached (median): `0.487 s` | Index: `0.068 s` | Simulate: `0.080 s` | Graph: `98 nodes / 168 edges` | JSON: `24,084 bytes`.
   - Dense 100k synthetic graph: build `9.167 s` (`453.0 MB`), reverse BFS `1.0203 s` (`26.0 MB`), SCC `1.726 s`, DOT `2.657 s`.
   - 23-module `butterfly/` self-index: cold cached `1.097 s`, warm cached `0.156 s`, uncached `0.502 s` (~3.2x warm speedup over uncached).

## Phase 12 Million-Node Scaling Experiment (`benchmarks/scale_1m.py`)

Measured on Windows 11 / CPython 3.14.3 (7.3 GB host RAM) using `tracemalloc` on deterministic `chain` graphs (`E = N - 1`, `reverse_bfs` with `max_depth=12`, `max_nodes=2000`):

| shape | nodes | edges | build s | build peak MB | reverse BFS s | SCC s | has_cycle s | status |
|---|---|---|---|---|---|---|---|---|
| chain | 1,000 | 999 | 0.023 | 1.3 | 0.00032 | 0.002 | 0.002 | MEASURED |
| chain | 10,000 | 9,999 | 0.219 | 13.2 | 0.00028 | 0.026 | 0.030 | MEASURED |
| chain | 100,000 | 99,999 | 2.516 | 140.4 | 0.00021 | 0.376 | 0.517 | MEASURED |
| chain | 250,000 | 249,999 | 6.708 | 345.3 | 0.00061 | 1.795 | 1.321 | MEASURED |
| chain | 500,000 | 499,999 | 12.764 | 691.8 | 0.00033 | 2.725 | 2.690 | MEASURED |
| chain | 1,000,000 | 999,999 | 26.391 | 1384.8 | 0.00051 | 5.586 | 5.681 | MEASURED |

Linear scaling (`~1.38 KB` traced peak per node+edge, `0.51 ms` bounded BFS at 1M nodes, `5.59 s` iterative Tarjan SCC at 1M nodes). Dense `1,000,000`-node / `6,000,000`-edge graphs remain memory-bound in pure-Python object allocation without switching to packed integer indices/Rust, whereas realistic repository workloads (< 100k nodes) fit comfortably inside the Python oracle.


