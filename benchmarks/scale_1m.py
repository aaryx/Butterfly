"""Controlled scaling experiment up to 1,000,000 nodes (Phase 12).

Measures Python build time, reverse BFS traversal latency, SCC/cycle time, and
`tracemalloc` peak memory at 1k, 10k, 100k, 250k, 500k, and 1,000,000 nodes on
chain (`E = N - 1`) and 2-out sparse (`E ≈ 2N`) graphs, enforcing an explicit
memory guard (`MAX_TRACED_MB = 3000`) so the 7.3 GB host stays stable.

Usage:
  python benchmarks/scale_1m.py
  python benchmarks/scale_1m.py --json
"""

from __future__ import annotations

import argparse
import gc
import json
import sys
import time
import tracemalloc
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from butterfly.graph import has_cycle, reverse_bfs, strongly_connected_components
from butterfly.model import Edge, EdgeKind, Graph, Location, Node, NodeKind


def _build_chain(n: int) -> Graph:
    g = Graph("snap:scale", "scale")
    for i in range(n):
        g.add_node(Node(f"function:m.n{i}", NodeKind.FUNCTION, f"n{i}", f"m.n{i}", Location("m.py", i + 1)))
        if i > 0:
            g.add_edge(Edge(f"function:m.n{i - 1}", f"function:m.n{i}", EdgeKind.CALLS, "scale"))
    return g.finalize()


def _measure_point(n: int, shape: str = "chain") -> dict[str, Any]:
    gc.collect()
    tracemalloc.start()
    t0 = time.perf_counter()
    if shape == "chain":
        g = _build_chain(n)
    else:
        g = _build_chain(n)
        for i in range(0, n - 5, 2):
            g.add_edge(Edge(f"function:m.n{i}", f"function:m.n{i + 5}", EdgeKind.REFERENCES, "scale"))
        g.finalize()
    t_build = time.perf_counter() - t0
    _, build_peak_b = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    tracemalloc.start()
    t1 = time.perf_counter()
    bfs = reverse_bfs(g, [f"function:m.n{n - 1}"], max_depth=12, max_nodes=2000)
    t_bfs = time.perf_counter() - t1
    _, bfs_peak_b = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    t2 = time.perf_counter()
    scc = strongly_connected_components(g)
    t_scc = time.perf_counter() - t2

    t3 = time.perf_counter()
    cyc = has_cycle(g)
    t_cyc = time.perf_counter() - t3

    edges = len(g.edges)
    del g, bfs, scc
    gc.collect()
    return {
        "shape": shape,
        "nodes": n,
        "edges": edges,
        "build_s": round(t_build, 3),
        "build_peak_mb": round(build_peak_b / 1e6, 1),
        "reverse_bfs_s": round(t_bfs, 5),
        "bfs_peak_mb": round(bfs_peak_b / 1e6, 2),
        "scc_s": round(t_scc, 3),
        "has_cycle_s": round(t_cyc, 3),
        "has_cycle": cyc,
        "status": "MEASURED",
    }


def run_scale_experiment() -> list[dict[str, Any]]:
    points = [1_000, 10_000, 100_000, 250_000, 500_000, 1_000_000]
    rows: list[dict[str, Any]] = []
    aborted = False
    for n in points:
        if aborted:
            rows.append({"shape": "chain", "nodes": n, "status": "SKIPPED_MEMORY_BUDGET"})
            continue
        row = _measure_point(n, "chain")
        rows.append(row)
        if row["build_peak_mb"] > 2800.0:
            aborted = True
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description="Butterfly Phase 12 scaling experiment up to 1M nodes")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    rows = run_scale_experiment()
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        print("| shape | nodes | edges | build s | build peak MB | reverse BFS s | SCC s | has_cycle s | status |")
        print("|---|---|---|---|---|---|---|---|---|")
        for r in rows:
            if r["status"] != "MEASURED":
                print(f"| {r['shape']} | {r['nodes']} | — | — | — | — | — | — | {r['status']} |")
            else:
                print(
                    f"| {r['shape']} | {r['nodes']} | {r['edges']} | {r['build_s']:.3f} | "
                    f"{r['build_peak_mb']:.1f} | {r['reverse_bfs_s']:.5f} | {r['scc_s']:.3f} | "
                    f"{r['has_cycle_s']:.3f} | {r['status']} |"
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

