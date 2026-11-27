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


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
