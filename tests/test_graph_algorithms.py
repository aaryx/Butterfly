"""Graph algorithm verification against an independent reachability oracle."""

from __future__ import annotations

import random
import unittest

from tests.support import ROOT  # noqa: F401  (ensures sys.path setup)

from butterfly.graph import (
    forward_bfs,
    has_cycle,
    reachable,
    reverse_bfs,
    shortest_path_edges,
    strongly_connected_components,
    to_dot,
)
from butterfly.model import Edge, EdgeKind, EdgeKind as EK, Graph, Location, Node, NodeKind


def node_kind(node_id: str) -> NodeKind:
    prefix = node_id.split(":", 1)[0]
    try:
        return NodeKind(prefix)
    except ValueError:
        return NodeKind.FUNCTION


def make_graph(edges, nodes=None) -> Graph:
    graph = Graph("snap:test", "test")
    node_ids = set(nodes or [])
    for src, kind, dst in edges:
        node_ids.add(src)
        node_ids.add(dst)
    for node_id in sorted(node_ids):
        graph.add_node(
            Node(node_id, node_kind(node_id), node_id.split(":")[-1], node_id)
        )
    for src, kind, dst in edges:
        graph.add_edge(Edge(src, dst, kind, "test"))
    return graph.finalize()


class TraversalTests(unittest.TestCase):
    def test_direct_and_transitive_dependents(self):
        graph = make_graph([
            ("a", EK.CALLS, "b"),
            ("b", EK.CALLS, "c"),
            ("c", EK.CALLS, "d"),
        ])
        result = reverse_bfs(graph, ["d"], edge_filter=lambda e: e.kind is EK.CALLS)
        self.assertEqual(result.depth["c"], 1)
        self.assertEqual(result.depth["b"], 2)
        self.assertEqual(result.depth["a"], 3)
        self.assertFalse(result.truncated)

    def test_cycle_terminates_and_is_deterministic(self):
        graph = make_graph([
            ("a", EK.CALLS, "b"),
            ("b", EK.CALLS, "c"),
            ("c", EK.CALLS, "a"),
        ])
        first = reverse_bfs(graph, ["a"], max_depth=50)
        second = reverse_bfs(graph, ["a"], max_depth=50)
        self.assertEqual(first.order, second.order)
        self.assertLessEqual(len(first.order), 3)
        self.assertTrue(has_cycle(graph))

    def test_budget_truncation_is_reported(self):
        edges = [(f"n{i}", EK.CALLS, f"n{i + 1}") for i in range(50)]
        graph = make_graph(edges)
        result = reverse_bfs(graph, ["n50"], max_depth=5)
        self.assertTrue(result.truncated)
        self.assertTrue(result.reasons)
        self.assertIn("n45", result.depth)
        self.assertEqual(result.depth["n45"], 5)
        self.assertNotIn("n44", result.depth)

    def test_node_budget_truncation(self):
        # Many direct dependents of one entity: the node budget must bite.
        edges = [(f"caller{i}", EK.CALLS, "root") for i in range(30)]
        graph = make_graph(edges)
        result = reverse_bfs(graph, ["root"], max_nodes=3)
        self.assertTrue(result.truncated)
        self.assertLessEqual(len(result.order), 4)

    def test_path_reconstruction_matches_edges(self):
        graph = make_graph([
            ("a", EK.CALLS, "b"),
            ("b", EK.CALLS, "c"),
        ])
        result = reverse_bfs(graph, ["c"])
        path = shortest_path_edges(graph, result.parent_edge, "c", "a")
        self.assertEqual([edge.kind for edge in path], [EK.CALLS, EK.CALLS])
        self.assertEqual(path[0].src, "b")
        self.assertEqual(path[-1].src, "a")

    def test_disconnected_nodes_are_not_reached(self):
        graph = make_graph([("a", EK.CALLS, "b"), ("x", EK.CALLS, "y")])
        result = reverse_bfs(graph, ["b"])
        self.assertNotIn("x", result.depth)
        self.assertNotIn("y", result.depth)

    def test_containment_edges_are_not_traversed_by_default_policy(self):
        graph = make_graph([
            ("module:m", EK.DEFINES, "f"),
            ("caller", EK.CALLS, "f"),
        ])
        result = reverse_bfs(graph, ["f"],
                             edge_filter=lambda e: e.kind is not EK.DEFINES)
        self.assertIn("caller", result.depth)
        self.assertNotIn("module:m", result.depth)


class OracleTests(unittest.TestCase):
    """Randomized differential testing against a simple reference implementation."""

    def test_random_graphs_match_oracle(self):
        rng = random.Random(20260101)
        for _ in range(40):
            node_count = rng.randint(2, 14)
            nodes = [f"n{i}" for i in range(node_count)]
            edges = []
            for _ in range(rng.randint(1, 3 * node_count)):
                src = rng.choice(nodes)
                dst = rng.choice(nodes)
                kind = rng.choice([EK.CALLS, EK.REFERENCES, EK.TESTS])
                edges.append((src, kind, dst))
            graph = make_graph(edges, nodes)
            start = rng.choice(nodes)
            kinds = [EK.CALLS, EK.REFERENCES]
            expected = reachable(graph, [start], kinds, reverse=True)
            result = reverse_bfs(graph, [start], edge_filter=lambda e: e.kind in kinds,
                                 max_depth=1000, max_nodes=10000)
            # The oracle also reports the start node when a cycle returns to it;
            # reverse_bfs reports reached *dependents* only.
            self.assertEqual(set(result.order), expected - {start})
            self.assertFalse(result.truncated)

    def test_forward_traversal_matches_reverse_on_inverted_graph(self):
        rng = random.Random(7)
        for _ in range(20):
            nodes = [f"n{i}" for i in range(6)]
            edges = [(rng.choice(nodes), EK.CALLS, rng.choice(nodes)) for _ in range(12)]
            graph = make_graph(edges, nodes)
            inverted = make_graph([(dst, kind, src) for src, kind, dst in edges], nodes)
            forward = forward_bfs(graph, ["n0"], max_depth=100, max_nodes=1000)
            backward = reverse_bfs(inverted, ["n0"], max_depth=100, max_nodes=1000)
            self.assertEqual(set(forward.order), set(backward.order))


class SccTests(unittest.TestCase):
    def test_components(self):
        graph = make_graph([
            ("a", EK.CALLS, "b"),
            ("b", EK.CALLS, "a"),
            ("b", EK.CALLS, "c"),
            ("d", EK.CALLS, "d"),
        ])
        components = strongly_connected_components(graph)
        self.assertIn(["a", "b"], components)
        self.assertIn(["d"], components)
        self.assertIn(["c"], components)

    def test_no_cycle(self):
        graph = make_graph([("a", EK.CALLS, "b"), ("b", EK.CALLS, "c")])
        self.assertFalse(has_cycle(graph))

    def test_self_loop_is_a_cycle(self):
        graph = make_graph([("a", EK.CALLS, "a")])
        self.assertTrue(has_cycle(graph))


class DotTests(unittest.TestCase):
    def test_escaping(self):
        graph = make_graph([('a"quote', EK.CALLS, "b")])
        dot = to_dot(graph)
        self.assertIn('\\"', dot)
        self.assertTrue(dot.startswith("digraph"))
        self.assertTrue(dot.rstrip().endswith("}"))


class IndependentPropertyOracleTests(unittest.TestCase):
    @staticmethod
    def _independent_reverse_distances(
        edges: list[tuple[str, EK, str]],
        starts: list[str],
        allowed: set[EK],
    ) -> dict[str, int]:
        from collections import deque

        adj: dict[str, set[str]] = {}
        for src, kind, dst in edges:
            if kind in allowed:
                adj.setdefault(dst, set()).add(src)
        dist: dict[str, int] = {}
        q: deque[str] = deque()
        for s in sorted(set(starts)):
            dist[s] = 0
            q.append(s)
        while q:
            cur = q.popleft()
            for prev in sorted(adj.get(cur, ())):
                if prev not in dist:
                    dist[prev] = dist[cur] + 1
                    q.append(prev)
        return {k: v for k, v in dist.items() if k not in set(starts)}

    def test_distances_paths_and_containment_suppression_across_60_random_graphs(self):
        allowed = {EK.CALLS, EK.REFERENCES, EK.READS, EK.IMPORTS}
        for seed in range(60):
            rng = random.Random(1000 + seed)
            n_nodes = rng.randint(4, 24)
            nodes = [f"n{i}" for i in range(n_nodes)]
            edges = []
            for _ in range(rng.randint(4, 3 * n_nodes)):
                kind = rng.choice([EK.CALLS, EK.REFERENCES, EK.READS, EK.IMPORTS, EK.DEFINES, EK.CONTAINS])
                edges.append((rng.choice(nodes), kind, rng.choice(nodes)))
            graph = make_graph(edges, nodes)
            starts = sorted({rng.choice(nodes) for _ in range(rng.randint(1, 3))})
            expected_dist = self._independent_reverse_distances(edges, starts, allowed)
            res = reverse_bfs(
                graph, starts,
                edge_filter=lambda e: e.kind in allowed,
                max_depth=1000, max_nodes=10000,
            )
            self.assertEqual({k: v for k, v in res.depth.items() if k not in set(starts)}, expected_dist, f"distance mismatch on seed {seed}")
            for target, dist in expected_dist.items():
                path = shortest_path_edges(graph, res.parent_edge, target, target)
                # Trace from any start using shortest_path_edges: find matching start
                matched = []
                for s in starts:
                    p = shortest_path_edges(graph, res.parent_edge, s, target)
                    if p and len(p) == dist:
                        matched = p
                        break
                self.assertEqual(len(matched), dist, f"bad path length for {target} seed {seed}")
                for e in matched:
                    self.assertIn(e.kind, allowed)
            # Containment-only nodes must never appear unless reachable via allowed edges.
            for k in expected_dist:
                self.assertGreater(expected_dist[k], 0)

    def test_edge_insertion_order_does_not_affect_bfs_determinism(self):
        rng = random.Random(909)
        nodes = [f"n{i}" for i in range(18)]
        base_edges = [(rng.choice(nodes), EK.CALLS, rng.choice(nodes)) for _ in range(45)]
        shuffled = list(base_edges)
        rng.shuffle(shuffled)
        g1 = make_graph(base_edges, nodes)
        g2 = make_graph(shuffled, nodes)
        r1 = reverse_bfs(g1, ["n0", "n3"], max_depth=8, max_nodes=50)
        r2 = reverse_bfs(g2, ["n3", "n0"], max_depth=8, max_nodes=50)
        self.assertEqual(r1.order, r2.order)
        self.assertEqual(r1.depth, r2.depth)
        self.assertEqual(r1.parent_edge, r2.parent_edge)

    def test_scc_partition_and_condensation_dag_across_40_random_graphs(self):
        for seed in range(40):
            rng = random.Random(5000 + seed)
            nodes = [f"v{i}" for i in range(rng.randint(3, 15))]
            edges = [(rng.choice(nodes), EK.CALLS, rng.choice(nodes)) for _ in range(rng.randint(2, 28))]
            graph = make_graph(edges, nodes)
            comps = strongly_connected_components(graph)
            flat = [n for c in comps for n in c]
            self.assertEqual(sorted(flat), sorted(nodes), f"not a partition on seed {seed}")
            self.assertEqual(len(flat), len(set(flat)))
            comp_of = {n: idx for idx, c in enumerate(comps) for n in c}
            # Reachability closure
            reach = {n: reachable(graph, [n], [EK.CALLS], reverse=False) for n in nodes}
            for u in nodes:
                for v in nodes:
                    mutual = (v in reach[u]) and (u in reach[v]) if u != v else True
                    self.assertEqual(comp_of[u] == comp_of[v], mutual, f"SCC mismatch ({u},{v}) seed {seed}")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
