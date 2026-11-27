"""Tests for enhanced patch comparison (compare) and bounded evidence slicing (slice)."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from tests.support import TempRepoCase, cli, run_git

from butterfly import engine


class CompareAndSliceTests(TempRepoCase):
    def _setup_repo(self) -> None:
        (self.repo / "app").mkdir(parents=True, exist_ok=True)
        (self.repo / "tests").mkdir(parents=True, exist_ok=True)
        (self.repo / ".butterfly").mkdir(parents=True, exist_ok=True)
        (self.repo / "app" / "__init__.py").write_text("", encoding="utf-8")
        (self.repo / "app" / "pricing.py").write_text(
            "def compute_total(amount: float) -> float:\n"
            "    if amount <= 0:\n"
            "        raise ValueError('bad amount')\n"
            "    return round(amount * 1.1, 2)\n",
            encoding="utf-8",
        )
        (self.repo / "app" / "checkout.py").write_text(
            "from app.pricing import compute_total\n"
            "\n"
            "def submit_order(amount: float) -> float:\n"
            "    return compute_total(amount)\n",
            encoding="utf-8",
        )
        (self.repo / "app" / "billing.py").write_text(
            "from app.checkout import submit_order\n"
            "\n"
            "def invoice_order(amount: float) -> float:\n"
            "    return submit_order(amount)\n",
            encoding="utf-8",
        )
        (self.repo / "tests" / "test_checkout.py").write_text(
            "from app.checkout import submit_order\n"
            "\n"
            "def test_submit() -> None:\n"
            "    assert submit_order(10) == 11.0\n",
            encoding="utf-8",
        )
        (self.repo / ".butterfly" / "workflows.json").write_text(
            json.dumps(
                {
                    "workflows": [
                        {
                            "id": "checkout_flow",
                            "name": "Checkout Flow",
                            "criticality": "high",
                            "members": ["function:app.checkout.submit_order"],
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        run_git(self.repo, "add", ".")
        run_git(self.repo, "commit", "-m", "initial clean graph")

    def test_compare_reports_deltas_and_smaller_not_safer_warning(self):
        self._setup_repo()
        left_patch = self.repo / "left.patch"
        right_patch = self.repo / "right.patch"

        # Left patch: keeps explicit call graph and removes an edge/changes boundary in pricing.
        left_patch.write_text(
            "--- a/app/pricing.py\n"
            "+++ b/app/pricing.py\n"
            "@@ -1,4 +1,4 @@\n"
            " def compute_total(amount: float) -> float:\n"
            "-    if amount <= 0:\n"
            "+    if amount < 0:\n"
            "         raise ValueError('bad amount')\n"
            "     return round(amount * 1.1, 2)\n",
            encoding="utf-8",
        )
        # Right patch: edits checkout.py to replace direct submit_order -> compute_total with
        # dynamic getattr lookup, reducing static affected entities while adding blocking unknown!
        right_patch.write_text(
            "--- a/app/checkout.py\n"
            "+++ b/app/checkout.py\n"
            "@@ -1,4 +1,4 @@\n"
            "-from app.pricing import compute_total\n"
            "+import importlib\n"
            " \n"
            " def submit_order(amount: float) -> float:\n"
            "-    return compute_total(amount)\n"
            "+    fn = getattr(importlib.import_module('app.pricing'), 'compute_total')\n"
            "+    return fn(amount)\n",
            encoding="utf-8",
        )

        proc = cli(
            str(self.repo),
            "compare",
            "--left",
            str(left_patch),
            "--right",
            str(right_patch),
            "--format",
            "json",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        diff = payload["diff"]

        self.assertIn("new_consequences", diff)
        self.assertIn("removed_consequences", diff)
        self.assertIn("shared_consequences", diff)
        self.assertIn("severity_deltas", diff)
        self.assertIn("uncertainty_delta", diff)
        self.assertIn("workflow_delta", diff)

        # Right has fewer affected entities (only invoice_order via checkout) OR more unresolved blocking
        self.assertGreater(diff["uncertainty_delta"]["unresolved_blocking_delta"], 0)
        if (
            diff["right"]["summary"]["affected_entities"]
            < diff["left"]["summary"]["affected_entities"]
        ):
            self.assertIsNotNone(diff["smaller_not_safer_warning"])
            self.assertIn("not evidence of safety", diff["smaller_not_safer_warning"])

        human_proc = cli(
            str(self.repo),
            "compare",
            "--left",
            str(left_patch),
            "--right",
            str(right_patch),
        )
        self.assertEqual(human_proc.returncode, 0, human_proc.stderr)
        self.assertIn("BUTTERFLY patch comparison", human_proc.stdout)
        self.assertIn("unresolved delta", human_proc.stdout)

    def test_slice_returns_bounded_secret_redacted_evidence_packet(self):
        self._setup_repo()
        # Working tree change with secret literal nearby to verify redaction
        (self.repo / "app" / "pricing.py").write_text(
            "API_KEY = 'super-secret-value-12345'\n"
            "TOKEN = 'ghp_1234567890abcdef123456'\n"
            "\n"
            "def compute_total(amount: float, fee: float = 0.0) -> float:\n"
            "    if amount < 0:\n"
            "        raise ValueError('bad amount')\n"
            "    unknown_helper = getattr(__builtins__, 'abs')\n"
            "    return round((amount + fee) * 1.1, 2)\n",
            encoding="utf-8",
        )
        analyze_proc = cli(str(self.repo), "analyze", "--working-tree", "--format", "json")
        self.assertEqual(analyze_proc.returncode, 0, analyze_proc.stderr)
        analysis = json.loads(analyze_proc.stdout)
        findings = analysis["impact"]["findings"]
        self.assertTrue(findings)
        impact_id = findings[0]["impact_id"]

        slice_no_src = cli(str(self.repo), "slice", impact_id, "--format", "json")
        self.assertEqual(slice_no_src.returncode, 0, slice_no_src.stderr)
        pkt_no_src = json.loads(slice_no_src.stdout)
        self.assertEqual(pkt_no_src["impact_id"], impact_id)
        self.assertFalse(pkt_no_src["source_included"])
        self.assertEqual(pkt_no_src["source_snippets"], [])
        self.assertGreaterEqual(pkt_no_src["unresolved_in_slice_count"], 1)

        slice_with_src = cli(
            str(self.repo),
            "slice",
            impact_id,
            "--include-source",
            "--context-lines",
            "5",
            "--format",
            "json",
        )
        self.assertEqual(slice_with_src.returncode, 0, slice_with_src.stderr)
        pkt_src = json.loads(slice_with_src.stdout)
        self.assertTrue(pkt_src["source_included"])
        self.assertTrue(pkt_src["source_snippets"])
        rendered = json.dumps(pkt_src["source_snippets"])
        self.assertNotIn("super-secret-value-12345", rendered)
        self.assertNotIn("ghp_1234567890abcdef123456", rendered)
        self.assertIn("[REDACTED]", rendered)

        # Determinism check
        again = engine.build_evidence_slice(
            str(self.repo), impact_id, include_source=True, context_lines=5
        )
        self.assertEqual(pkt_src, again)

        missing = cli(str(self.repo), "slice", "IMPACT-999999", "--format", "json")
        self.assertEqual(missing.returncode, 2)


if __name__ == "__main__":
    unittest.main()

