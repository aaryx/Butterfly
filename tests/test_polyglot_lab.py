"""End-to-end polyglot verification against fixtures/butterfly-polyglot-commerce-lab."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from butterfly import engine
from butterfly.model import EdgeKind, NodeKind, Resolution
from tests.support import ROOT, cli, commit_all, run_git

POLYGLOT_FIXTURE = ROOT / "fixtures" / "butterfly-polyglot-commerce-lab"


class PolyglotCommerceLabTests(unittest.TestCase):
    def _copy_fixture(self) -> tuple[tempfile.TemporaryDirectory[str], Path]:
        td = tempfile.TemporaryDirectory(prefix="butterfly-polyglot-")
        repo = Path(td.name) / "repo"
        shutil.copytree(POLYGLOT_FIXTURE, repo)
        run_git(repo, "init", "-q")
        run_git(repo, "add", "-A")
        run_git(repo, "commit", "-qm", "initial polyglot fixture")
        return td, repo

    def test_snapshot_builds_all_three_services_and_keeps_dynamic_honest(self):
        td, repo = self._copy_fixture()
        try:
            proc = cli(str(repo), "coverage", "--format", "json")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            cov = json.loads(proc.stdout)
            self.assertEqual(cov["analysis_status"], "PARTIAL")
            self.assertGreaterEqual(cov["unresolved"]["blocking"], 1)

            strict_proc = cli(str(repo), "check", "--working-tree", "--strict")
            self.assertEqual(strict_proc.returncode, 4)

            indexed = engine.index_repository(str(repo), use_cache=False)
            ep_qualnames = {
                n.qualname
                for n in indexed.build.graph.nodes.values()
                if n.kind is NodeKind.ENDPOINT
            }
            self.assertIn("billing::POST /v1/charges", ep_qualnames)
            self.assertIn("orders::POST /v1/charges", ep_qualnames)

            consume_edges = [
                e for e in indexed.build.graph.edges.values() if e.kind is EdgeKind.CONSUMES_API
            ]
            self.assertTrue(consume_edges)
            self.assertTrue(all(e.resolution is Resolution.INFERRED for e in consume_edges))
            self.assertTrue(any(e.dst == "endpoint:billing::POST /v1/charges" for e in consume_edges))
            self.assertFalse(any(e.dst == "endpoint:orders::POST /v1/charges" for e in consume_edges))
        finally:
            td.cleanup()

    def test_cross_language_signature_auth_sql_openapi_and_slice(self):
        td, repo = self._copy_fixture()
        try:
            handlers = repo / "services" / "billing" / "app" / "handlers.py"
            handlers.write_text(
                "\"\"\"Billing HTTP route handlers and domain checks.\"\"\"\n"
                "\n"
                "from services.billing.app.db import insert_payment_row\n"
                "\n"
                "\n"
                "def require_api_key(token: str) -> bool:\n"
                "    if not token or len(token) < 24:\n"
                "        raise PermissionError('invalid billing api key')\n"
                "    return True\n"
                "\n"
                "\n"
                "def record_charge(order_id: str, amount: float, currency: str, idempotency_key: str) -> dict:\n"
                "    if amount <= 0:\n"
                "        raise ValueError('amount must be positive')\n"
                "    insert_payment_row(order_id, amount, currency)\n"
                "    bus.publish('payment.settled', namespace='prod')\n"
                "    return {'order_id': order_id, 'amount': amount, 'currency': currency, 'status': 'settled'}\n"
                "\n"
                "\n"
                "@app.post('/v1/charges')\n"
                "def create_charge(order_id: str, amount: float, currency: str = 'USD', token: str = '') -> dict:\n"
                "    require_api_key(token)\n"
                "    return record_charge(order_id, amount, currency, idempotency_key='k')\n",
                encoding="utf-8",
            )
            migration_v3 = repo / "migrations" / "003_rename_amount.sql"
            migration_v3.write_text(
                "ALTER TABLE payments RENAME COLUMN amount TO gross_amount;\n",
                encoding="utf-8",
            )
            openapi_file = repo / "services" / "billing" / "openapi.json"
            openapi_doc = json.loads(openapi_file.read_text(encoding="utf-8"))
            openapi_doc["paths"]["/v1/charges"]["post"]["responses"].pop("402", None)
            openapi_file.write_text(json.dumps(openapi_doc, indent=2), encoding="utf-8")
            commit_all(repo, "Breaking charge signature, auth threshold, SQL rename, OpenAPI response removal")

            proc = cli(
                str(repo),
                "analyze",
                "--base",
                "HEAD~1",
                "--head",
                "HEAD",
                "--format",
                "json",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            doc = json.loads(proc.stdout)
            findings = doc["impact"]["findings"]
            affected_qualnames = {f["affected"]["qualname"] for f in findings}

            # Propagates across Python handler -> scoped endpoint -> TS SDK -> TS checkout -> TS test
            self.assertIn("services.billing.app.handlers.create_charge", affected_qualnames)
            self.assertIn("billing::POST /v1/charges", affected_qualnames)
            self.assertIn("services.storefront.src.apiClient.submitExplicitBillingCharge", affected_qualnames)
            self.assertIn("services.storefront.src.checkout.CheckoutCoordinator.run", affected_qualnames)
            self.assertIn("services.storefront.tests.checkout.test.testCheckoutRuns", affected_qualnames)
            # Event consumer in TS affected via event:prod:payment.settled
            self.assertIn("services.storefront.src.apiClient.onPaymentSettled", affected_qualnames)

            # Negative invariant: unrelated orders service endpoint & handler MUST NOT be affected
            self.assertNotIn("orders::POST /v1/charges", affected_qualnames)
            self.assertNotIn("services.orders.app.handlers.reserve_order_charge", affected_qualnames)

            # Behavioral signals + failure mode present on auth & signature findings
            changes = doc["change_set"]["changes"]
            req_key_change = next(
                (c for c in changes if "require_api_key" in c.get("qualname", "")), None
            )
            self.assertIsNotNone(req_key_change)
            self.assertIn("auth_check_changed", req_key_change.get("behavioral_signals", []))
            self.assertTrue(
                any(f.get("failure_mode") == "changed_authorization_behavior" for f in findings)
            )
            # OpenAPI response_status_removed & SQL rename migration surfaced with live_db_note
            self.assertTrue(any(c.get("category") == "contract_changed" for c in changes))
            migrations_cov = doc["coverage"].get("migrations", {})
            self.assertIn("live database state is unknown", migrations_cov.get("live_db_note", "").lower())
            self.assertTrue(
                any(
                    t.get("kind") == "column_renamed" and "payments.amount -> payments.gross_amount" in t.get("target", "")
                    for t in migrations_cov.get("breaking_transitions", [])
                )
            )

            # Test selection picks both Python and TS tests
            selected_tests = {t["test"] for t in doc["tests"]["selected"]}
            self.assertIn("services.billing.tests.test_billing.test_create_charge_contract", selected_tests)
            self.assertIn("services.storefront.tests.checkout.test.testCheckoutRuns", selected_tests)

            # Slice command extracts bounded evidence for a real finding
            first_id = findings[0]["impact_id"]
            sl_proc = cli(str(repo), "slice", first_id, "--include-source", "--format", "json")
            self.assertEqual(sl_proc.returncode, 0, sl_proc.stderr)
            sl_doc = json.loads(sl_proc.stdout)
            self.assertEqual(sl_doc["impact_id"], first_id)
            self.assertTrue(sl_doc["source_snippets"])
        finally:
            td.cleanup()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()

