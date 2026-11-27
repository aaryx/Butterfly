"""Bounded repository and symbol evolution analyzer.

Analyzes a bounded window of historical Git commits using read-only plumbing and
``FactCache`` to track structural growth, coupling shifts, cycle trends, and
historical co-change correlations.

Honesty invariant:
* Historical co-change pairs are explicitly labeled ``historical_correlation``
  and are NEVER promoted to causal dependency edges.
"""

from __future__ import annotations

from collections import Counter
from itertools import combinations
from typing import Any

from . import gitutil
from .architecture import detect_cycles
from .config import load_config
from .engine import _build, load_services_file, load_workflows
from .errors import GitError
from .model import CONTAINMENT_EDGES, EdgeKind, Graph
from .semdiff import compute_changes
from .source import git_snapshot
from .store import FactCache

MAX_EVOLUTION_COMMITS = 40


def _cross_module_edges(graph: Graph) -> int:
    count = 0
    for edge in graph.edges.values():
        if edge.kind in CONTAINMENT_EDGES:
            continue
        s = graph.nodes.get(edge.src)
        d = graph.nodes.get(edge.dst)
        if s is None or d is None:
            continue
        s_loc = s.location.path if s.location else ""
        d_loc = d.location.path if d.location else ""
        if s_loc and d_loc:
            if s_loc != d_loc:
                count += 1
        else:
            s_mod = s.qualname.split(".", 1)[0]
            d_mod = d.qualname.split(".", 1)[0]
            if s_mod != d_mod:
                count += 1
    return count


def analyze_evolution(
    root: str,
    *,
    rev_range: str = "HEAD",
    limit: int = 15,
    use_cache: bool = True,
) -> dict[str, Any]:
    if not gitutil.is_repository(root):
        raise GitError("not a Git repository", hint="initialize Git or pass --path <repo>")

    cap = max(2, min(int(limit), MAX_EVOLUTION_COMMITS))
    commits = gitutil.rev_list(root, rev_range, max_count=cap)
    if not commits:
        raise GitError(f"no commits matched range {rev_range!r}")

    cfg = load_config(root)
    workflows = load_workflows(root)
    services = load_services_file(root)
    cache = FactCache(root, config_fingerprint=cfg.fingerprint()) if use_cache else None

    snapshots_data: list[dict[str, Any]] = []
    cochange_files: Counter[tuple[str, str]] = Counter()
    churn_files: Counter[str] = Counter()

    prev_graph: Graph | None = None
    prev_snap = None
    try:
        for sha, subj in commits:
            snap = git_snapshot(root, sha, cfg, label=f"git:{sha[:10]}")
            build = _build(snap, workflows, cache, services)
            g = build.graph
            cycles = detect_cycles(g)
            cross = _cross_module_edges(g)
            blocking_unres = sum(1 for u in build.unresolved if u.get("blocking", True))
            changed_in_commit: list[str] = []
            if prev_graph is not None and prev_snap is not None:
                cs = compute_changes(prev_graph, g, old_snapshot=prev_snap, new_snapshot=snap)
                touched = sorted({c.path for c in cs.changes if c.path})
                changed_in_commit = touched
                for p in touched:
                    churn_files[p] += 1
                for a, b in combinations(touched[:25], 2):
                    cochange_files[(a, b)] += 1

            snapshots_data.append({
                "commit": sha,
                "short_sha": sha[:10],
                "subject": subj[:120],
                "nodes": len(g.nodes),
                "edges": len(g.edges),
                "cross_module_edges": cross,
                "cycles": len(cycles),
                "blocking_unresolved": blocking_unres,
                "changed_semantic_files": changed_in_commit,
            })
            prev_graph = g
            prev_snap = snap
    finally:
        if cache is not None:
            cache.close()

    first = snapshots_data[0]
    last = snapshots_data[-1]
    correlations = [
        {
            "file_a": a,
            "file_b": b,
            "co_change_count": cnt,
            "provenance": "historical_correlation",
            "note": "Historical co-change is statistical correlation only; never inferred as a causal dependency.",
        }
        for (a, b), cnt in cochange_files.most_common(15)
        if cnt >= 1
    ]

    return {
        "schema_version": 1,
        "range": rev_range,
        "commits_analyzed": len(snapshots_data),
        "trends": {
            "node_delta": last["nodes"] - first["nodes"],
            "edge_delta": last["edges"] - first["edges"],
            "cross_module_edge_delta": last["cross_module_edges"] - first["cross_module_edges"],
            "cycle_delta": last["cycles"] - first["cycles"],
            "unresolved_delta": last["blocking_unresolved"] - first["blocking_unresolved"],
        },
        "timeline": snapshots_data,
        "top_churn_files": [{"path": p, "commits": c} for p, c in churn_files.most_common(15)],
        "co_change_correlations": correlations,
    }


def symbol_history(
    root: str,
    symbol: str,
    *,
    rev_range: str = "HEAD",
    limit: int = 15,
    use_cache: bool = True,
) -> dict[str, Any]:
    if not gitutil.is_repository(root):
        raise GitError("not a Git repository")

    cap = max(2, min(int(limit), MAX_EVOLUTION_COMMITS))
    commits = gitutil.rev_list(root, rev_range, max_count=cap)
    if not commits:
        raise GitError(f"no commits matched range {rev_range!r}")

    cfg = load_config(root)
    workflows = load_workflows(root)
    services = load_services_file(root)
    cache = FactCache(root, config_fingerprint=cfg.fingerprint()) if use_cache else None

    events: list[dict[str, Any]] = []
    cochanged_symbols: Counter[str] = Counter()
    prev_graph: Graph | None = None
    prev_snap = None
    matched_target = ""

    try:
        for sha, subj in commits:
            snap = git_snapshot(root, sha, cfg, label=f"git:{sha[:10]}")
            build = _build(snap, workflows, cache, services)
            g = build.graph
            matches = g.find(symbol)
            if matches:
                matched_target = matches[0].qualname
            if prev_graph is not None and prev_snap is not None:
                cs = compute_changes(prev_graph, g, old_snapshot=prev_snap, new_snapshot=snap)
                hit_changes = [
                    c for c in cs.changes
                    if symbol == c.qualname
                    or c.qualname.endswith("." + symbol)
                    or symbol in c.qualname
                ]
                if hit_changes:
                    others = sorted({
                        c.qualname for c in cs.changes
                        if c.qualname not in {h.qualname for h in hit_changes}
                    })
                    for o in others[:25]:
                        cochanged_symbols[o] += 1
                    events.append({
                        "commit": sha,
                        "short_sha": sha[:10],
                        "subject": subj[:120],
                        "categories": sorted({h.category for h in hit_changes}),
                        "details": [h.detail for h in hit_changes[:5]],
                    })
            prev_graph = g
            prev_snap = snap
    finally:
        if cache is not None:
            cache.close()

    return {
        "schema_version": 1,
        "symbol_query": symbol,
        "resolved_symbol": matched_target or symbol,
        "commits_scanned": len(commits),
        "change_events": events,
        "historical_co_changes": [
            {
                "symbol": sym,
                "count": cnt,
                "provenance": "historical_correlation",
                "note": "Co-changed in the same historical commits; not a static dependency edge.",
            }
            for sym, cnt in cochanged_symbols.most_common(12)
        ],
    }

