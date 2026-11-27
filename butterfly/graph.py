"""Graph algorithms with explicit budgets.

Every traversal is bounded in depth and in visited nodes. Reaching a budget
always sets ``truncated`` so callers report an incomplete analysis instead of a
complete-looking one.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Iterable, Sequence

from .model import Edge, EdgeKind, Graph, NodeKind

EdgeFilter = Callable[[Edge], bool]


def kind_filter(kinds: Iterable[EdgeKind]) -> EdgeFilter:
    allowed = {k.value for k in kinds}
    return lambda edge: edge.kind.value in allowed


@dataclass
class TraversalResult:
    order: list[str] = field(default_factory=list)
    depth: dict[str, int] = field(default_factory=dict)
    parent_edge: dict[str, str] = field(default_factory=dict)
    visited_edges: int = 0
    truncated: bool = False
    reasons: list[str] = field(default_factory=list)

    def nodes_in_order(self) -> list[str]:
        return list(self.order)

    def to_dict(self) -> dict[str, object]:
        return {
            "visited_nodes": len(self.order),
            "visited_edges": self.visited_edges,
            "max_depth_reached": max(self.depth.values()) if self.depth else 0,
            "truncated": self.truncated,
            "truncation_reasons": list(self.reasons),
        }


def reverse_bfs(
    graph: Graph,
    starts: Sequence[str],
    *,
    edge_filter: EdgeFilter | None = None,
    max_depth: int = 8,
    max_nodes: int = 2000,
    include_starts: bool = False,
) -> TraversalResult:
    """Breadth-first traversal following edges backwards (dependent direction).

    Deterministic: start nodes and each expansion are processed in sorted order.
    """
    result = TraversalResult()
    queue: deque[tuple[str, int]] = deque()
    for node_id in sorted(set(starts)):
        if node_id not in graph.nodes:
            continue
        result.depth[node_id] = 0
        if include_starts:
            result.order.append(node_id)
        queue.append((node_id, 0))
    seen = set(result.depth)
    while queue:
        node_id, depth = queue.popleft()
        if depth >= max_depth:
            if graph.in_edges(node_id):
                result.truncated = True
                result.reasons.append(f"max_depth {max_depth} reached at {node_id}")
            continue
        for edge in graph.in_edges(node_id):
            result.visited_edges += 1
            if edge_filter is not None and not edge_filter(edge):
                continue
            source = edge.src
            if source in seen:
                continue
            if len(seen) >= max_nodes + len(starts):
                result.truncated = True
                result.reasons.append(f"max_nodes {max_nodes} reached")
                return result
            seen.add(source)
            result.depth[source] = depth + 1
            result.parent_edge[source] = edge.id
            result.order.append(source)
            queue.append((source, depth + 1))
    return result


def forward_bfs(
    graph: Graph,
    starts: Sequence[str],
    *,
    edge_filter: EdgeFilter | None = None,
    max_depth: int = 8,
    max_nodes: int = 2000,
) -> TraversalResult:
    result = TraversalResult()
    queue: deque[tuple[str, int]] = deque()
    for node_id in sorted(set(starts)):
        if node_id not in graph.nodes:
            continue
        result.depth[node_id] = 0
        queue.append((node_id, 0))
    seen = set(result.depth)
    while queue:
        node_id, depth = queue.popleft()
        if depth >= max_depth:
            result.truncated = True
            continue
        for edge in graph.out_edges(node_id):
            result.visited_edges += 1
            if edge_filter is not None and not edge_filter(edge):
                continue
            if edge.dst in seen:
                continue
            if len(seen) >= max_nodes + len(starts):
                result.truncated = True
                result.reasons.append(f"max_nodes {max_nodes} reached")
                return result
            seen.add(edge.dst)
            result.depth[edge.dst] = depth + 1
            result.parent_edge[edge.dst] = edge.id
            result.order.append(edge.dst)
            queue.append((edge.dst, depth + 1))
    return result


def shortest_path_edges(graph: Graph, parents: dict[str, str], start: str,
                        target: str) -> list[Edge]:
    """Reconstruct the representative *reverse* path recorded by ``reverse_bfs``.

    ``parents[dep]`` holds the edge ``dep -> downstream`` that first reached
    ``dep``, so walking to the origin follows ``edge.dst`` from ``target`` (the
    dependent) up to ``start`` (the changed entity). The result is returned in
    dependent-to-change order, which is the order evidence is reported in.
    """
    path: list[Edge] = []
    current = target
    guard = 0
    while current != start and guard < len(parents) + 2:
        edge_id = parents.get(current)
        if edge_id is None:
            return []
        edge = graph.edges.get(edge_id)
        if edge is None:
            return []
        path.append(edge)
        current = edge.dst
        guard += 1
    if current != start:
        return []
    path.reverse()
    return path


def strongly_connected_components(graph: Graph,
                                  edge_filter: EdgeFilter | None = None) -> list[list[str]]:
    """Iterative Tarjan; components are sorted for deterministic output."""
    index_counter = 0
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: dict[str, bool] = {}
    stack: list[str] = []
    components: list[list[str]] = []

    def successors(node_id: str) -> list[str]:
        out = []
        for edge in graph.out_edges(node_id):
            if edge_filter is None or edge_filter(edge):
                out.append(edge.dst)
        return sorted(set(out))

    for root in sorted(graph.nodes):
        if root in index:
            continue
        work: list[tuple[str, int, list[str]]] = [(root, 0, successors(root))]
        index[root] = low[root] = index_counter
        index_counter += 1
        stack.append(root)
        on_stack[root] = True
        while work:
            node_id, position, children = work[-1]
            if position < len(children):
                child = children[position]
                work[-1] = (node_id, position + 1, children)
                if child not in index:
                    index[child] = low[child] = index_counter
                    index_counter += 1
                    stack.append(child)
                    on_stack[child] = True
                    work.append((child, 0, successors(child)))
                elif on_stack.get(child):
                    low[node_id] = min(low[node_id], index[child])
            else:
                work.pop()
                if work:
                    parent = work[-1][0]
                    low[parent] = min(low[parent], low[node_id])
                if low[node_id] == index[node_id]:
                    component: list[str] = []
                    while True:
                        member = stack.pop()
                        on_stack[member] = False
                        component.append(member)
                        if member == node_id:
                            break
                    components.append(sorted(component))
    return sorted(components, key=lambda c: (-len(c), c))


def has_cycle(graph: Graph, edge_filter: EdgeFilter | None = None) -> bool:
    return any(len(c) > 1 for c in strongly_connected_components(graph, edge_filter)) or any(
        edge.src == edge.dst and (edge_filter is None or edge_filter(edge))
        for edge in graph.edges.values()
    )


def reachable(graph: Graph, starts: Sequence[str], kinds: Iterable[EdgeKind],
              *, reverse: bool = True) -> set[str]:
    """Simple reference implementation used as a test oracle."""
    allowed = {k.value for k in kinds}
    seen: set[str] = set()
    stack = [s for s in starts if s in graph.nodes]
    while stack:
        node_id = stack.pop()
        edges = graph.in_edges(node_id) if reverse else graph.out_edges(node_id)
        for edge in edges:
            if edge.kind.value not in allowed:
                continue
            neighbour = edge.src if reverse else edge.dst
            if neighbour not in seen:
                seen.add(neighbour)
                stack.append(neighbour)
    return seen


def to_dot(graph: Graph, *, max_nodes: int = 5000, kinds: Iterable[EdgeKind] | None = None,
           label: str | None = None) -> str:
    """Emit Graphviz DOT. Node ids are quoted and escaped, never interpolated raw."""
    def esc(text: str) -> str:
        return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")

    allowed = {k.value for k in kinds} if kinds else None
    lines = [f'digraph "{esc(label or graph.label or "butterfly")}" {{', "  rankdir=LR;"]
    selected = sorted(graph.nodes.values(), key=lambda n: n.id)[:max_nodes]
    keep = {n.id for n in selected}
    for node in selected:
        shape = {
            NodeKind.MODULE: "folder",
            NodeKind.FUNCTION: "box",
            NodeKind.METHOD: "box",
            NodeKind.CLASS: "box3d",
            NodeKind.TEST: "component",
            NodeKind.ENDPOINT: "hexagon",
            NodeKind.TABLE: "cylinder",
            NodeKind.COLUMN: "cylinder",
            NodeKind.EVENT: "parallelogram",
            NodeKind.CONFIG_KEY: "note",
            NodeKind.ENV_VAR: "note",
            NodeKind.WORKFLOW: "doubleoctagon",
            NodeKind.EXTERNAL: "ellipse",
            NodeKind.REPOSITORY: "tripleoctagon",
            NodeKind.CONSTANT: "plaintext",
            NodeKind.MIGRATION: "tab",
        }.get(node.kind, "box")
        lines.append(f'  "{esc(node.id)}" [label="{esc(node.qualname)}", shape={shape}];')
    for edge in sorted(graph.edges.values(), key=lambda e: e.id):
        if edge.src not in keep or edge.dst not in keep:
            continue
        if allowed is not None and edge.kind.value not in allowed:
            continue
        lines.append(f'  "{esc(edge.src)}" -> "{esc(edge.dst)}" [label="{esc(edge.kind.value)}"];')
    lines.append("}")
    return "\n".join(lines) + "\n"
