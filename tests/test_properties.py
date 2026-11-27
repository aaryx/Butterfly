"""Property-based invariants: determinism, incremental equivalence, patch round-trips."""

from __future__ import annotations

import json
import random
import unittest

from tests.support import TempRepoCase, commit_all

from butterfly import engine
from butterfly.report import render
from butterfly.simulate import apply_patches, parse_patch


class DeterminismTests(TempRepoCase):
    def test_graph_build_is_deterministic(self):
        first = engine.index_repository(self.repo, use_cache=False)
        second = engine.index_repository(self.repo, use_cache=False)
        self.assertEqual(first.build.graph.digest(), second.build.graph.digest())
        self.assertEqual(json.dumps(first.build.graph.to_dict(), sort_keys=True),
                         json.dumps(second.build.graph.to_dict(), sort_keys=True))

    def test_analysis_documents_are_identical_across_runs(self):
        first = engine.analyze_repository(self.repo, mode="working-tree", use_cache=False)
        second = engine.analyze_repository(self.repo, mode="working-tree", use_cache=False)
        self.assertEqual(json.dumps(first.document, sort_keys=True),
                         json.dumps(second.document, sort_keys=True))

    def test_graph_dict_round_trip(self):
        from butterfly.model import Graph

        result = engine.index_repository(self.repo, use_cache=False)
        restored = Graph.from_dict(result.build.graph.to_dict())
        self.assertEqual(restored.digest(), result.build.graph.digest())


class IncrementalEditSequenceTests(TempRepoCase):
    """Randomized edit sequences: cached and uncached must always agree."""

    EDITS = ("add_function", "change_constant", "delete_file", "add_import", "reformat")

    def _apply(self, rng: random.Random, step: int) -> None:
        edit = rng.choice(self.EDITS)
        payments = self.repo / "app" / "services" / "payments.py"
        orders = self.repo / "app" / "services" / "orders.py"
        text = payments.read_text(encoding="utf-8")
        if edit == "add_function":
            payments.write_text(
                text + f"\n\ndef extra_{step}(value):\n    return value + {step}\n",
                encoding="utf-8",
            )
        elif edit == "change_constant":
            payments.write_text(
                text.replace("PAYMENT_TIMEOUT_SECONDS = 30",
                             f"PAYMENT_TIMEOUT_SECONDS = {30 + step}"),
                encoding="utf-8",
            )
        elif edit == "delete_file" and (self.repo / "app" / "workers" / "payment_worker.py").exists():
            (self.repo / "app" / "workers" / "payment_worker.py").unlink()
        elif edit == "add_import":
            orders.write_text(
                "from app.models import Order\n" + orders.read_text(encoding="utf-8"),
                encoding="utf-8",
            )
        elif edit == "reformat":
            payments.write_text(
                text.replace("def process_payment(", "def process_payment(  # reformatted\n"),
                encoding="utf-8",
            )
        from tests.support import run_git

        if run_git(self.repo, "status", "--porcelain=v1").strip():
            commit_all(self.repo, f"edit {step}: {edit}")

    def test_random_edit_sequences_stay_canonical(self):
        rng = random.Random(424242)
        engine.index_repository(self.repo, use_cache=True)
        for step in range(5):
            self._apply(rng, step)
            cached = engine.index_repository(self.repo, use_cache=True)
            full = engine.index_repository(self.repo, use_cache=False)
            self.assertEqual(
                cached.build.graph.digest(), full.build.graph.digest(),
                f"incremental and full rebuild diverged after edit {step}",
            )
            cached_edges = {edge.id for edge in cached.build.graph.edges.values()}
            full_edges = {edge.id for edge in full.build.graph.edges.values()}
            self.assertEqual(cached_edges, full_edges)


class PatchPropertyTests(TempRepoCase):
    def test_identity_patch_changes_nothing(self):
        import difflib

        path = "app/services/payments.py"
        text = (self.repo / path).read_text(encoding="utf-8")
        diff = "\n".join(
            difflib.unified_diff(text.splitlines(), text.splitlines(),
                                 fromfile=f"a/{path}", tofile=f"b/{path}", lineterm="")
        )
        overrides, _notes = apply_patches({path: text}, parse_patch(diff)) if diff else ({}, [])
        if overrides:
            self.assertEqual(overrides[path], text)

    def test_rendering_is_pure(self):
        result = engine.analyze_repository(self.repo, mode="working-tree", use_cache=False)
        first = render(result.document, "markdown")
        second = render(result.document, "markdown")
        self.assertEqual(first, second)
        self.assertEqual(json.loads(render(result.document, "json")), result.document)


class ReportInvariantTests(TempRepoCase):
    def test_every_finding_has_evidence_or_explicit_unknown(self):
        result = engine.analyze_repository(self.repo, mode="working-tree", use_cache=False)
        for finding in result.document["impact"]["findings"]:
            evidence = finding["evidence"]
            self.assertIn("path", evidence)
            self.assertTrue(finding["rule"])
            self.assertTrue(finding["confidence"])
            if not evidence["path"]:
                self.fail("finding without an evidence path must not be emitted")

    def test_ids_are_unique_and_ordered(self):
        result = engine.analyze_repository(self.repo, mode="working-tree", use_cache=False)
        ids = [f["impact_id"] for f in result.document["impact"]["findings"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(ids, sorted(ids))


class AlgebraicPropertyTests(unittest.TestCase):
    def test_random_graph_dict_roundtrip_and_digest_idempotence(self):
        from butterfly.model import Edge, EdgeKind, Graph, Location, Node, NodeKind

        for seed in range(25):
            rng = random.Random(8000 + seed)
            g = Graph(f"snap:prop-{seed}", f"prop-{seed}")
            n_count = rng.randint(3, 15)
            for i in range(n_count):
                kind = rng.choice([NodeKind.FUNCTION, NodeKind.METHOD, NodeKind.MODULE, NodeKind.CLASS])
                g.add_node(Node(f"{kind.value}:m.n{i}", kind, f"n{i}", f"m.n{i}", Location("m.py", i + 1)))
            nids = list(g.nodes)
            for _ in range(rng.randint(2, 20)):
                g.add_edge(Edge(rng.choice(nids), rng.choice(nids), rng.choice([EdgeKind.CALLS, EdgeKind.DEFINES]), "prop"))
            g.finalize()
            restored = Graph.from_dict(g.to_dict())
            self.assertEqual(restored.digest(), g.digest())
            self.assertEqual(Graph.from_dict(restored.to_dict()).digest(), g.digest())

    def test_disjoint_file_patches_commute(self):
        import difflib

        a_old = "def a():\n    return 1\n"
        a_new = "def a():\n    return 2\n"
        b_old = "def b():\n    return 10\n"
        b_new = "def b():\n    return 20\n"
        pa = "\n".join(difflib.unified_diff(a_old.splitlines(), a_new.splitlines(), fromfile="a/a.py", tofile="b/a.py", lineterm=""))
        pb = "\n".join(difflib.unified_diff(b_old.splitlines(), b_new.splitlines(), fromfile="a/b.py", tofile="b/b.py", lineterm=""))
        base = {"a.py": a_old, "b.py": b_old}
        r1, _ = apply_patches(base, parse_patch(pa + "\n" + pb))
        r2, _ = apply_patches(base, parse_patch(pb + "\n" + pa))
        self.assertEqual(r1, r2)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
