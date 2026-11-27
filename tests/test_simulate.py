"""Counterfactual simulation: overlays only, working tree untouched."""

from __future__ import annotations

import difflib
import hashlib
import json
import unittest

from tests.support import TempRepoCase, cli, run_git

from butterfly import engine
from butterfly.errors import PatchError
from butterfly.simulate import apply_patches, parse_patch


def snapshot_state(repo) -> tuple[str, dict[str, str]]:
    status = run_git(repo, "status", "--porcelain=v1")
    hashes = {}
    for path in sorted(repo.rglob("*.py")):
        if ".butterfly" in path.parts:
            continue
        hashes[str(path.relative_to(repo))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return status, hashes


def make_patch(repo, path: str, old: str, new: str) -> str:
    original = (repo / path).read_text(encoding="utf-8")
    if old not in original:
        raise AssertionError(f"patch target not found in {path}")
    updated = original.replace(old, new, 1)
    diff = difflib.unified_diff(
        original.splitlines(), updated.splitlines(),
        fromfile=f"a/{path}", tofile=f"b/{path}", lineterm="",
    )
    return "\n".join(diff) + "\n"


class PatchSimulationTests(TempRepoCase):
    def test_simulation_reports_value_change_and_leaves_tree_untouched(self):
        before_status, before_hashes = snapshot_state(self.repo)
        patch = make_patch(self.repo, "app/services/payments.py",
                           "PAYMENT_TIMEOUT_SECONDS = 30", "PAYMENT_TIMEOUT_SECONDS = 60")
        result = engine.simulate_patch(self.repo, parse_patch(patch))
        document = result.document
        categories = {c["category"] for c in document["change_set"]["changes"]}
        self.assertIn("value_changed", categories)
        affected = {f["affected"]["qualname"] for f in document["impact"]["findings"]}
        self.assertIn("app.services.payments.process_payment", affected)
        self.assertIn("simulation", document["comparison"]["mode"])
        after_status, after_hashes = snapshot_state(self.repo)
        self.assertEqual(before_status, after_status)
        self.assertEqual(before_hashes, after_hashes)
        self.assertFalse(document["comparison"]["worktree_modified"])

    def test_signature_patch_via_cli(self):
        patch = make_patch(self.repo, "app/services/payments.py",
                           'def process_payment(order_id, amount, currency="USD", *, '
                           'idempotency_key=None):',
                           "def process_payment(order_id, amount, *, idempotency_key=None):")
        patch_path = self.tmp / "change.patch"
        patch_path.write_text(patch, encoding="utf-8")
        result = cli(self.repo, "simulate", "--patch", str(patch_path), "--format", "json")
        self.assertEqual(result.returncode, 0, result.stderr)
        document = json.loads(result.stdout)
        categories = {c["category"] for c in document["change_set"]["changes"]}
        self.assertIn("signature_changed", categories)
        self.assertIn("app.services.orders.create_order",
                      {f["affected"]["qualname"] for f in document["impact"]["findings"]})

    def test_compare_two_patches(self):
        first = self.tmp / "first.patch"
        second = self.tmp / "second.patch"
        first.write_text(make_patch(self.repo, "app/services/payments.py",
                                    "PAYMENT_TIMEOUT_SECONDS = 30",
                                    "PAYMENT_TIMEOUT_SECONDS = 60"), encoding="utf-8")
        second.write_text(make_patch(self.repo, "app/services/inventory.py",
                                     "def reserve(sku, quantity):",
                                     "def reserve(sku, quantity, warehouse=None):"),
                          encoding="utf-8")
        result = cli(self.repo, "compare", "--left", str(first), "--right", str(second),
                     "--format", "json")
        self.assertEqual(result.returncode, 0, result.stderr)
        document = json.loads(result.stdout)
        self.assertTrue(document["diff"]["only_in_left"])
        self.assertTrue(document["diff"]["only_in_right"])
        self.assertNotEqual(document["diff"]["only_in_left"], document["diff"]["only_in_right"])

    def test_simulate_and_compare_in_one_command(self):
        first = self.tmp / "first.patch"
        second = self.tmp / "second.patch"
        first.write_text(make_patch(self.repo, "app/services/payments.py",
                                    "PAYMENT_TIMEOUT_SECONDS = 30",
                                    "PAYMENT_TIMEOUT_SECONDS = 60"), encoding="utf-8")
        second.write_text(make_patch(self.repo, "app/services/payments.py",
                                     "PAYMENT_TIMEOUT_SECONDS = 30",
                                     "PAYMENT_TIMEOUT_SECONDS = 90"), encoding="utf-8")
        result = cli(self.repo, "simulate", "--patch", str(first),
                     "--compare-with", str(second), "--format", "json")
        self.assertEqual(result.returncode, 0, result.stderr)
        document = json.loads(result.stdout)
        self.assertEqual(document["comparison"]["mode"], "compare-patches")

    def test_removal_simulation(self):
        result = cli(self.repo, "simulate", "--remove",
                     "app.services.payments.process_payment", "--format", "json")
        self.assertEqual(result.returncode, 0, result.stderr)
        document = json.loads(result.stdout)
        self.assertEqual(document["change_set"]["changes"][0]["category"], "entity_removed")
        affected = {f["affected"]["qualname"] for f in document["impact"]["findings"]}
        self.assertIn("app.services.orders.create_order", affected)
        self.assertIn("app.api.checkout", affected)

    def test_unknown_symbol_is_config_error(self):
        result = cli(self.repo, "simulate", "--remove", "no.such.symbol")
        self.assertEqual(result.returncode, 2)
        self.assertIn("E_CONFIG", result.stderr)

    def test_patch_that_does_not_apply_is_rejected(self):
        patch = (
            "--- a/app/services/payments.py\n"
            "+++ b/app/services/payments.py\n"
            "@@ -1,4 +1,4 @@\n"
            "-this line does not exist\n"
            "+replacement\n"
        )
        with self.assertRaises(PatchError):
            apply_patches({"app/services/payments.py": "line one\nline two\n"}, parse_patch(patch))

    def test_malformed_patch_is_rejected(self):
        with self.assertRaises(PatchError):
            parse_patch("this is not a diff at all\n")

    def test_hunk_outside_file_is_rejected(self):
        patch = (
            "--- a/app/services/payments.py\n"
            "+++ b/app/services/payments.py\n"
            "@@ -999,1 +999,1 @@\n"
            "-x\n"
            "+y\n"
        )
        with self.assertRaises(PatchError):
            apply_patches({"app/services/payments.py": "line\n"}, parse_patch(patch))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
