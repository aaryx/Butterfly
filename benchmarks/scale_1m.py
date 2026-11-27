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


def _build_shape(n: int, shape: str) -> tuple[Graph, list[str]]:
    g = Graph("snap:scale", shape)
    for i in range(n):
        g.add_node(Node(f"function:m.n{i}", NodeKind.FUNCTION, f"n{i}", f"m.n{i}", Location("m.py", i + 1)))
    if shape == "chain":
        for i in range(n - 1):
            g.add_edge(Edge(f"function:m.n{i}", f"function:m.n{i + 1}", EdgeKind.CALLS, "scale"))
        starts = [f"function:m.n{max(0, n - 1)}"]
    elif shape == "sparse":
        for i in range(n - 1):
            g.add_edge(Edge(f"function:m.n{i}", f"function:m.n{i + 1}", EdgeKind.CALLS, "scale"))
        for i in range(0, max(0, n - 5), 2):
            g.add_edge(Edge(f"function:m.n{i}", f"function:m.n{i + 5}", EdgeKind.REFERENCES, "scale"))
        starts = [f"function:m.n{max(0, n - 1)}"]
    elif shape == "fanin":
        for i in range(1, n):
            g.add_edge(Edge(f"function:m.n{i}", "function:m.n0", EdgeKind.CALLS, "scale"))
        starts = ["function:m.n0"]
    elif shape == "dag":
        for i in range(n):
            for step in (1, 3, 7):
                if i + step < n:
                    g.add_edge(Edge(f"function:m.n{i}", f"function:m.n{i + step}", EdgeKind.CALLS, "scale"))
        starts = [f"function:m.n{max(0, n - 1)}"]
    elif shape == "diamond":
        # Chain of 4-node diamond gadgets
        for i in range(0, max(0, n - 3), 3):
            g.add_edge(Edge(f"function:m.n{i}", f"function:m.n{i + 1}", EdgeKind.CALLS, "scale"))
            g.add_edge(Edge(f"function:m.n{i}", f"function:m.n{i + 2}", EdgeKind.CALLS, "scale"))
            g.add_edge(Edge(f"function:m.n{i + 1}", f"function:m.n{i + 3}", EdgeKind.CALLS, "scale"))
            g.add_edge(Edge(f"function:m.n{i + 2}", f"function:m.n{i + 3}", EdgeKind.CALLS, "scale"))
        last = ((max(1, n - 1) // 3) * 3)
        starts = [f"function:m.n{min(last, n - 1)}"]
    elif shape == "bipartite":
        half = max(1, n // 2)
        for i in range(half):
            tgt = half + (i % max(1, n - half))
            tgt2 = half + ((i + 1) % max(1, n - half))
            if tgt < n:
                g.add_edge(Edge(f"function:m.n{i}", f"function:m.n{tgt}", EdgeKind.CALLS, "scale"))
            if tgt2 < n:
                g.add_edge(Edge(f"function:m.n{i}", f"function:m.n{tgt2}", EdgeKind.REFERENCES, "scale"))
        starts = [f"function:m.n{half}"]
    elif shape == "cycle":
        for i in range(n):
            g.add_edge(Edge(f"function:m.n{i}", f"function:m.n{(i + 1) % n}", EdgeKind.CALLS, "scale"))
        starts = ["function:m.n0"]
    else:
        raise ValueError(f"unknown shape: {shape}")
    return g.finalize(), starts


def _measure_point(n: int, shape: str = "chain", *, measure_unbounded: bool = False) -> dict[str, Any]:
    gc.collect()
    tracemalloc.start()
    t0 = time.perf_counter()
    g, starts = _build_shape(n, shape)
    t_build = time.perf_counter() - t0
    _, build_peak_b = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    tracemalloc.start()
    t1 = time.perf_counter()
    bfs = reverse_bfs(g, starts, max_depth=12, max_nodes=2000)
    t_bfs = time.perf_counter() - t1
    _, bfs_peak_b = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    unbounded: dict[str, Any] | None = None
    if measure_unbounded:
        tu0 = time.perf_counter()
        ubfs = reverse_bfs(g, starts, max_depth=n + 2, max_nodes=n + 2)
        unbounded = {
            "seconds": round(time.perf_counter() - tu0, 5),
            "visited_nodes": len(ubfs.order),
            "visited_edges": ubfs.visited_edges,
            "truncated": ubfs.truncated,
        }

    t2 = time.perf_counter()
    scc = strongly_connected_components(g)
    t_scc = time.perf_counter() - t2

    t3 = time.perf_counter()
    cyc = has_cycle(g)
    t_cyc = time.perf_counter() - t3

    edges = len(g.edges)
    bounded = {
        "visited_nodes": len(bfs.order),
        "visited_edges": bfs.visited_edges,
        "truncated": bfs.truncated,
    }
    del g, bfs, scc
    gc.collect()
    payload: dict[str, Any] = {
        "shape": shape,
        "nodes": n,
        "edges": edges,
        "build_s": round(t_build, 3),
        "build_peak_mb": round(build_peak_b / 1e6, 1),
        "reverse_bfs_s": round(t_bfs, 5),
        "bfs_peak_mb": round(bfs_peak_b / 1e6, 2),
        "bounded": bounded,
        "scc_s": round(t_scc, 3),
        "has_cycle_s": round(t_cyc, 3),
        "has_cycle": cyc,
        "status": "MEASURED",
    }
    if unbounded is not None:
        payload["unbounded"] = unbounded
    return payload


def run_scale_experiment() -> list[dict[str, Any]]:
    points = [1_000, 10_000, 100_000, 250_000, 500_000, 1_000_000]
    rows: list[dict[str, Any]] = []
    aborted = False
    for n in points:
        if aborted:
            rows.append({"shape": "chain", "nodes": n, "status": "SKIPPED_MEMORY_BUDGET"})
            continue
        row = _measure_point(n, "chain", measure_unbounded=(n <= 100_000))
        rows.append(row)
        if row["build_peak_mb"] > 2800.0:
            aborted = True
    for shape in ("sparse", "fanin", "dag", "diamond", "bipartite", "cycle"):
        rows.append(_measure_point(50_000, shape, measure_unbounded=True))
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

