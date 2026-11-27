"""Consequence propagation semantics."""

from __future__ import annotations

import unittest

from tests.support import ROOT  # noqa: F401

from butterfly import impact as impact_mod
from butterfly.model import (
    Confidence,
    Edge,
    EdgeKind as EK,
    Graph,
    Location,
    Node,
    NodeKind,
    Resolution,
    Severity,
)
from butterfly.semdiff import ChangeSet, EntityChange

from tests.test_graph_algorithms import make_graph


def change(node_id: str, category: str = "signature_changed", side: str = "both") -> EntityChange:
    return EntityChange(node_id=node_id, category=category, side=side,
                        node_kind="function", qualname=node_id.split(":")[-1],
                        path="app.py", line=1, detail="test change")


def change_set(*changes: EntityChange) -> ChangeSet:
    return ChangeSet(changes=list(changes), file_changes=[], old_snapshot="old", new_snapshot="new")


class PropagationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.graph = make_graph([
            ("function:caller", EK.CALLS, "function:target"),
            ("function:caller2", EK.CALLS, "function:caller"),
            ("test:t", EK.TESTS, "function:caller"),
        ])

    def test_callers_are_found_transitively(self):
        report = impact_mod.analyze(self.graph, self.graph,
                                    change_set(change("function:target")))
        affected = {f.affected.id for f in report.findings}
        self.assertEqual(affected, {"function:caller", "function:caller2", "test:t"})
        depths = {f.affected.id: f.depth for f in report.findings}
        self.assertEqual(depths["function:caller"], 1)
        self.assertEqual(depths["function:caller2"], 2)

    def test_containment_never_propagates(self):
        graph = make_graph([
            ("module:m", EK.DEFINES, "function:target"),
            ("function:caller", EK.CALLS, "function:target"),
        ])
        report = impact_mod.analyze(graph, graph, change_set(change("function:target")))
        self.assertNotIn("module:m", {f.affected.id for f in report.findings})

    def test_body_change_does_not_traverse_schema_edges(self):
        graph = make_graph([
            ("function:writer", EK.WRITES, "table:orders"),
            ("function:caller", EK.CALLS, "function:writer"),
        ])
        report = impact_mod.analyze(graph, graph,
                                    change_set(change("function:writer", "body_changed")))
        self.assertEqual({f.affected.id for f in report.findings}, {"function:caller"})

    def test_value_change_reaches_configuration_and_tests(self):
        graph = make_graph([
            ("function:f", EK.REFERENCES, "constant:TIMEOUT"),
            ("test:t", EK.TESTS, "function:f"),
        ])
        report = impact_mod.analyze(graph, graph,
                                    change_set(change("constant:TIMEOUT", "value_changed")))
        self.assertEqual({f.affected.id for f in report.findings}, {"function:f", "test:t"})

    def test_severity_rubric(self):
        graph = make_graph([
            ("function:caller", EK.CALLS, "function:target"),
            ("test:t", EK.TESTS, "function:target"),
        ])
        report = impact_mod.analyze(graph, graph, change_set(change("function:target")))
        by_node = {f.affected.id: f for f in report.findings}
        self.assertIs(by_node["function:caller"].severity, Severity.HIGH)
        self.assertIs(by_node["test:t"].severity, Severity.INFO)

    def test_deduplicated_with_shortest_path(self):
        graph = make_graph([
            ("function:a", EK.CALLS, "function:target"),
            ("function:a", EK.REFERENCES, "function:target"),
        ])
        report = impact_mod.analyze(graph, graph, change_set(change("function:target")))
        self.assertEqual(len([f for f in report.findings if f.affected.id == "function:a"]), 1)

    def test_disconnected_components_are_not_reported(self):
        graph = make_graph([
            ("function:caller", EK.CALLS, "function:target"),
            ("function:island", EK.CALLS, "function:other"),
        ])
        report = impact_mod.analyze(graph, graph, change_set(change("function:target")))
        self.assertNotIn("function:island", {f.affected.id for f in report.findings})

    def test_budget_truncation_is_visible(self):
        edges = [(f"function:n{i}", EK.CALLS, f"function:n{i + 1}") for i in range(30)]
        graph = make_graph(edges)
        report = impact_mod.analyze(graph, graph, change_set(change("function:n30")),
                                    max_depth=3)
        self.assertTrue(report.truncated)
        self.assertTrue(report.truncation_reasons)

    def test_findings_have_stable_ids(self):
        first = impact_mod.analyze(self.graph, self.graph, change_set(change("function:target")))
        second = impact_mod.analyze(self.graph, self.graph, change_set(change("function:target")))
        self.assertEqual([f.impact_id for f in first.findings],
                         [f.impact_id for f in second.findings])
        self.assertEqual(first.findings[0].impact_id, "IMPACT-0001")

    def test_evidence_path_edges_exist_in_graph(self):
        report = impact_mod.analyze(self.graph, self.graph,
                                    change_set(change("function:target")))
        for finding in report.findings:
            for edge in finding.path:
                self.assertIn(edge.id, self.graph.edges)

    def test_explain_returns_structured_evidence(self):
        report = impact_mod.analyze(self.graph, self.graph,
                                    change_set(change("function:target")))
        target = report.findings[0].impact_id
        explained = impact_mod.explain(report.findings, target)
        self.assertIsNotNone(explained)
        self.assertIn("evidence", explained)
        self.assertIn("path", explained["evidence"])
        self.assertEqual(impact_mod.explain(report.findings, "IMPACT-9999"), None)


class ContractRuleTests(unittest.TestCase):
    def test_contract_change_uses_consumer_edges(self):
        graph = make_graph([
            ("function:client", EK.CONSUMES_API, "endpoint:POST /checkout"),
        ])
        report = impact_mod.analyze(
            graph, graph,
            change_set(change("endpoint:POST /checkout", "contract_changed")),
        )
        finding = report.findings[0]
        self.assertEqual(finding.affected.id, "function:client")
        self.assertEqual(finding.consequence.value, "potential_consequence")

    def test_higher_severity_findings_sort_before_lower_severity(self):
        graph = make_graph([
            ("function:caller_high", EK.CALLS, "function:removed_fn"),
            ("function:caller_low", EK.CALLS, "function:body_fn"),
        ])
        cs = change_set(
            change("function:removed_fn", "entity_removed"),
            change("function:body_fn", "body_changed"),
        )
        report = impact_mod.analyze(graph, graph, cs)
        self.assertEqual([f.affected.id for f in report.findings], ["function:caller_high", "function:caller_low"])

    def test_forward_event_propagation_and_namespace_isolation(self):
        from tests.test_resolution import build
        from butterfly.semdiff import compute_changes

        base = {
            "app.py": (
                "class EventBus:\n"
                "    def __init__(self, namespace=''): pass\n"
                "    def publish(self, t, **kw): pass\n"
                "    def subscribe(self, t): return lambda f: f\n\n"
                "bus_prod = EventBus(namespace='prod')\n"
                "bus_stage = EventBus(namespace='staging')\n\n"
                "def process_payment(amount):\n"
                "    bus_prod.publish('payment.processed', amount=amount)\n\n"
                "@bus_prod.subscribe('payment.processed')\n"
                "def update_inventory(amount):\n"
                "    return amount\n\n"
                "def create_order():\n"
                "    return update_inventory(10)\n\n"
                "@bus_stage.subscribe('payment.processed')\n"
                "def stage_only_worker(amount):\n"
                "    return amount\n"
            ),
        }
        updated = {
            "app.py": base["app.py"].replace("def process_payment(amount):", "def process_payment(amount, currency='USD'):")
        }
        old_b = build(base)
        new_b = build(updated)
        cs = compute_changes(old_b.graph, new_b.graph)
        report = impact_mod.analyze(old_b.graph, new_b.graph, cs)
        affected_ids = {f.affected.id for f in report.findings}
        self.assertIn("function:app.update_inventory", affected_ids)
        self.assertIn("function:app.create_order", affected_ids)
        self.assertNotIn("function:app.stage_only_worker", affected_ids)
        ev_finding = next(f for f in report.findings if f.affected.id == "function:app.update_inventory")
        self.assertEqual(ev_finding.rule, "R13-EVENT-FLOW")
        self.assertEqual(ev_finding.consequence.value, "potential_consequence")

    def test_dynamic_event_topic_records_blocking_dynamic_event(self):
        from tests.test_resolution import build

        res = build({
            "app.py": (
                "class EventBus:\n"
                "    def publish(self, t, **kw): pass\n"
                "bus = EventBus()\n"
                "def send_dyn(topic):\n"
                "    bus.publish(topic, x=1)\n"
            ),
        })
        self.assertTrue(any(u["category"] == "dynamic_event" and u["blocking"] for u in res.unresolved))

    def test_removed_event_topic_preserves_old_snapshot_subscribers(self):
        from tests.test_resolution import build
        from butterfly.semdiff import compute_changes

        base = {
            "app.py": (
                "class EventBus:\n"
                "    def publish(self, t, **kw): pass\n"
                "    def subscribe(self, t): return lambda f: f\n"
                "bus = EventBus()\n"
                "def send(): bus.publish('legacy.event', x=1)\n"
                "@bus.subscribe('legacy.event')\n"
                "def on_legacy(x): return x\n"
            ),
        }
        updated = {
            "app.py": (
                "class EventBus:\n"
                "    def publish(self, t, **kw): pass\n"
                "    def subscribe(self, t): return lambda f: f\n"
                "bus = EventBus()\n"
                "def send(): return 0\n"
                "@bus.subscribe('new.event')\n"
                "def on_legacy(x): return x\n"
            ),
        }
        old_b = build(base)
        new_b = build(updated)
        cs = compute_changes(old_b.graph, new_b.graph)
        report = impact_mod.analyze(old_b.graph, new_b.graph, cs)
        self.assertIn("function:app.on_legacy", {f.affected.id for f in report.findings})

    def test_container_findings_deprioritized_without_losing_evidence(self):
        from tests.test_resolution import build
        from butterfly.semdiff import compute_changes

        base = {
            "a.py": "def helper(x):\n    return x\n",
            "b.py": "from a import helper\n\ndef caller():\n    return helper(2)\n",
        }
        updated = {
            "a.py": "def helper(x, y=0):\n    return x + y\n",
            "b.py": base["b.py"],
        }
        old_b = build(base)
        new_b = build(updated)
        from butterfly.model import Edge, EdgeKind
        old_b.graph.add_edge(Edge("module:b", "function:a.helper", EdgeKind.REFERENCES, "test"))
        old_b.graph.finalize()
        new_b.graph.add_edge(Edge("module:b", "function:a.helper", EdgeKind.REFERENCES, "test"))
        new_b.graph.finalize()
        cs = compute_changes(old_b.graph, new_b.graph)
        report = impact_mod.analyze(old_b.graph, new_b.graph, cs)
        caller_idx = next(
            (i for i, f in enumerate(report.findings) if f.affected.id == "function:b.caller"), None
        )
        self.assertIsNotNone(caller_idx)
        mod_findings = [f for f in report.findings if f.affected.kind in (NodeKind.MODULE, NodeKind.REPOSITORY)]
        self.assertTrue(mod_findings)
        for i, f in enumerate(report.findings):
            if f.affected.kind in (NodeKind.MODULE, NodeKind.REPOSITORY):
                self.assertEqual(f.severity.value, "info")
                self.assertGreater(i, caller_idx)
        self.assertIn("container_findings", report.summary)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
