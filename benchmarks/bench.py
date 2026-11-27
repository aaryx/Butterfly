"""Reproducible Butterfly benchmarks.

Two workloads are measured and never mixed:

* **Synthetic graphs** isolate the graph engine (build, reverse traversal,
  strongly connected components, DOT serialisation) so the numbers do not depend
  on parser behaviour.
* **The acceptance fixture** measures the whole pipeline (discovery, parse,
  resolve, differencing, impact, policy, report) including cold and warm cache.

Usage (standard library only, no extra dependencies):

    python benchmarks/bench.py                # markdown table on stdout
    python benchmarks/bench.py --json         # machine-readable results
    python benchmarks/bench.py --sizes 1000 10000

Every number printed is measured on the machine that ran the command. Nothing in
this file invents, extrapolates or rounds a result into a claim.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
import tracemalloc

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from butterfly import engine  # noqa: E402
from butterfly.graph import has_cycle, reverse_bfs, strongly_connected_components, to_dot  # noqa: E402
from butterfly.model import (  # noqa: E402
    DEPENDENCY_EDGES,
    Edge,
    EdgeKind,
    Graph,
    Node,
    NodeKind,
    Location,
)

FIXTURE = os.path.join(ROOT, "fixtures", "butterfly-commerce-lab")


# ---------------------------------------------------------------------------
# synthetic graphs
# ---------------------------------------------------------------------------
def _node(index: int) -> Node:
    name = f"f{index}"
    return Node(
        id=f"function:pkg.mod{index // 100}.{name}",
        kind=NodeKind.FUNCTION,
        name=name,
        qualname=f"pkg.mod{index // 100}.{name}",
        location=Location(f"pkg/mod{index // 100}.py", index + 1),
    )


def synthetic_graph(size: int, shape: str) -> Graph:
    """Build a deterministic synthetic graph of ``size`` nodes."""
    graph = Graph(snapshot_id=f"bench:{shape}:{size}", label=shape)
    nodes = [_node(i) for i in range(size)]
    for node in nodes:
        graph.add_node(node)

    def link(src: int, dst: int) -> None:
        if src == dst:
            return
        graph.add_edge(
            Edge(
                src=nodes[src].id,
                dst=nodes[dst].id,
                kind=EdgeKind.CALLS,
                method="synthetic",
                location=Location(nodes[src].location.path, nodes[src].location.line),
            )
        )

    if shape == "chain":
        for i in range(size - 1):
            link(i, i + 1)
    elif shape == "fanout":
        # A hub that everything calls, plus a small amount of local structure.
        for i in range(1, size):
            link(i, 0)
    elif shape == "cycle":
        for i in range(size):
            link(i, (i + 1) % size)
    elif shape == "sparse":
        for i in range(1, size):
            link(i, i - 1)
            link(i, i // 2)
            link(i, min(size - 1, i + 1))
    elif shape == "dense":
        for i in range(size):
            for step in (1, 2, 3, 5, 8, 13):
                link(i, (i * 7 + step) % size)
    else:  # pragma: no cover - guarded by argparse choices
        raise SystemExit(f"unknown shape: {shape}")
    graph.finalize()
    return graph


def timed(func, repeats: int = 1):
    """Return (best_seconds, median_seconds, peak_python_bytes)."""
    samples: list[float] = []
    peak = 0
    for _ in range(repeats):
        tracemalloc.start()
        start = time.perf_counter()
        func()
        elapsed = time.perf_counter() - start
        _, current_peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        samples.append(elapsed)
        peak = max(peak, current_peak)
    return min(samples), statistics.median(samples), peak


def bench_synthetic(size: int, shape: str) -> dict:
    build = timed(lambda: synthetic_graph(size, shape), repeats=1)
    graph = synthetic_graph(size, shape)
    starts = [next(iter(sorted(graph.nodes)))]
    traversal = timed(
        lambda: reverse_bfs(
            graph,
            starts,
            edge_filter=lambda e: e.kind in DEPENDENCY_EDGES,
            max_depth=12,
            max_nodes=max(1, size),
        ),
        repeats=3,
    )
    scc = timed(lambda: strongly_connected_components(graph), repeats=1)
    cycle = timed(lambda: has_cycle(graph), repeats=1)
    dot = timed(lambda: to_dot(graph, max_nodes=size), repeats=1)
    return {
        "shape": shape,
        "nodes": len(graph.nodes),
        "edges": len(graph.edges),
        "build_s": build[0],
        "reverse_bfs_s": traversal[1],
        "scc_s": scc[0],
        "has_cycle_s": cycle[0],
        "dot_s": dot[0],
        "build_peak_mb": build[2] / (1024 * 1024),
        "traversal_peak_mb": traversal[2] / (1024 * 1024),
    }


# ---------------------------------------------------------------------------
# end-to-end pipeline on the acceptance fixture
# ---------------------------------------------------------------------------
def _git(*args: str, cwd: str) -> str:
    result = subprocess.run(
        ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout


def bench_pipeline(repeats: int = 3) -> dict:
    """Measure the full pipeline against a throwaway copy of the fixture."""
    with tempfile.TemporaryDirectory(prefix="butterfly-bench-") as tmp:
        repo = os.path.join(tmp, "repo")
        import shutil

        shutil.copytree(FIXTURE, repo)
        _git("init", "-q", "-b", "main", cwd=repo)
        _git("add", "-A", cwd=repo)
        _git(
            "-c", "user.email=bench@butterfly.invalid",
            "-c", "user.name=bench",
            "commit", "-qm", "base",
            cwd=repo,
        )
        # A real edit so the diff/impact path is exercised.
        api = os.path.join(repo, "app", "services", "payments.py")
        with open(api, encoding="utf-8") as handle:
            text = handle.read()
        edited = text.replace(
            'def process_payment(order_id, amount, currency="USD", *, idempotency_key=None):',
            "def process_payment(order_id, *, idempotency_key=None):",
        )
        assert edited != text, "benchmark edit no longer matches the fixture"
        with open(api, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(edited)
        _git("add", "-A", cwd=repo)
        _git(
            "-c", "user.email=bench@butterfly.invalid",
            "-c", "user.name=bench",
            "commit", "-qm", "change",
            cwd=repo,
        )

        # Cold cache: remove any cache directory created by earlier phases.
        cache_file = os.path.join(repo, ".butterfly", "cache.sqlite3")
        if os.path.exists(cache_file):
            os.remove(cache_file)

        def analyze(use_cache: bool):
            return engine.analyze_repository(
                repo, mode="base-head", base="HEAD~1", head="HEAD", use_cache=use_cache
            )

        cold = timed(lambda: analyze(True), repeats=1)
        warm = timed(lambda: analyze(True), repeats=repeats)
        no_cache = timed(lambda: analyze(False), repeats=repeats)
        index = timed(lambda: engine.index_repository(repo), repeats=1)
        simulate = timed(lambda: engine.simulate_removal(repo, "app.services.payments.process_payment"),
                         repeats=1)
        result = analyze(True)
        document = result.document if hasattr(result, "document") else {}
        report_size = len(json.dumps(document, sort_keys=True))
        return {
            "cold_analyze_s": cold[0],
            "warm_analyze_s": warm[1],
            "no_cache_analyze_s": no_cache[1],
            "index_s": index[0],
            "simulate_removal_s": simulate[0],
            "fixture_files": document.get("files", {}),
            "graph": document.get("graphs", {}).get("new", {}).get("stats", {}),
            "findings": len(document.get("impact", {}).get("findings", [])),
            "report_bytes": report_size,
        }


def environment() -> dict:
    return {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor() or "unknown",
        "cpu_count": os.cpu_count(),
        "git": subprocess.run(["git", "--version"], capture_output=True, text=True).stdout.strip(),
        "butterfly": __import__("butterfly").__version__,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Butterfly benchmarks")
    parser.add_argument("--sizes", type=int, nargs="+", default=[1000, 10000, 100000])
    parser.add_argument("--shapes", nargs="+",
                        default=["chain", "fanout", "cycle", "sparse", "dense"])
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--json", action="store_true", help="emit JSON instead of markdown")
    parser.add_argument("--skip-pipeline", action="store_true")
    args = parser.parse_args(argv)

    report: dict = {"environment": environment(), "synthetic": [], "pipeline": None}
    for size in args.sizes:
        for shape in args.shapes:
            report["synthetic"].append(bench_synthetic(size, shape))
    if not args.skip_pipeline:
        report["pipeline"] = bench_pipeline(repeats=args.repeats)

    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0

    env = report["environment"]
    print("# Butterfly benchmark results\n")
    print(f"- Python {env['python']} on {env['platform']} ({env['machine']})")
    print(f"- CPUs: {env['cpu_count']}; {env['git']}; butterfly {env['butterfly']}")
    print(f"- Traversal budget: depth 12, max_nodes = graph size\n")
    print("## Synthetic graphs (graph engine only)\n")
    print("| shape | nodes | edges | build s | reverse BFS s | SCC s | has_cycle s | DOT s "
          "| build peak MB | BFS peak MB |")
    print("|" + "---|" * 10)
    for row in report["synthetic"]:
        print(
            f"| {row['shape']} | {row['nodes']} | {row['edges']} | {row['build_s']:.3f} "
            f"| {row['reverse_bfs_s']:.4f} | {row['scc_s']:.3f} | {row['has_cycle_s']:.3f} "
            f"| {row['dot_s']:.3f} | {row['build_peak_mb']:.1f} | {row['traversal_peak_mb']:.1f} |"
        )
    pipe = report.get("pipeline")
    if pipe:
        print("\n## Full pipeline on fixtures/butterfly-commerce-lab\n")
        print("| measurement | value |")
        print("|---|---|")
        print(f"| cold analyze (empty cache) | {pipe['cold_analyze_s']:.3f} s |")
        print(f"| warm analyze (median of 3) | {pipe['warm_analyze_s']:.3f} s |")
        print(f"| analyze without cache (median) | {pipe['no_cache_analyze_s']:.3f} s |")
        print(f"| index | {pipe['index_s']:.3f} s |")
        print(f"| simulate symbol removal | {pipe['simulate_removal_s']:.3f} s |")
        stats = pipe["graph"]
        print(f"| graph | {stats.get('nodes')} nodes / {stats.get('edges')} edges |")
        print(f"| findings in the measured change | {pipe['findings']} |")
        print(f"| JSON report size | {pipe['report_bytes']} bytes |")
    print("\nMeasured on the machine that ran this command; no result is extrapolated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
