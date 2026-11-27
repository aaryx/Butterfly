"""Tests for cross-language consequence bridging and service-scoped identity (Phase 6)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from butterfly import engine
from butterfly.model import EdgeKind, NodeKind, Resolution
from tests.support import commit_all, run_git


def _polyglot_repo(files: dict[str, str], tmp: Path) -> Path:
    repo = tmp / "polyglot"
    repo.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    run_git(repo, "init", "-q")
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-qm", "base")
    return repo


class CrossLanguageBridgingTests(unittest.TestCase):
    def test_python_backend_change_propagates_across_http_and_event_to_typescript(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _polyglot_repo(
                {
                    ".butterfly/config.json": json.dumps(
                        {"schema_version": 1, "languages": ["python", "typescript", "javascript"]}
                    ),
                    "openapi.json": json.dumps(
                        {
                            "openapi": "3.0.3",
                            "paths": {
                                "/orders": {
                                    "post": {
                                        "requestBody": {
                                            "content": {
                                                "application/json": {
                                                    "schema": {"required": ["sku"], "properties": {"sku": {"type": "string"}}}
                                                }
                                            }
                                        },
                                        "responses": {
                                            "201": {
                                                "content": {
                                                    "application/json": {
                                                        "schema": {"properties": {"order_id": {"type": "string"}, "total": {"type": "number"}}}
                                                    }
                                                }
                                            }
                                        },
                                    }
                                }
                            },
                        }
                    ),
                    "backend/api.py": (
                        "def create_order_record(sku: str) -> dict:\n"
                        "    bus.publish('order.created', namespace='prod')\n"
                        "    return {'order_id': sku, 'total': 10}\n\n"
                        "@app.post('/orders')\n"
                        "def post_orders(sku: str):\n"
                        "    return create_order_record(sku)\n"
                    ),
                    "web/client.ts": (
                        "export async function submitOrder(sku: string) {\n"
                        "  return fetch('/orders', { method: 'POST' });\n"
                        "}\n"
                        "export function onOrderCreated() {\n"
                        "  eventBus.on('order.created', () => {}, { namespace: 'prod' });\n"
                        "}\n"
                    ),
                    "web/checkout.test.ts": (
                        "import { submitOrder } from './client';\n"
                        "test('submits order', () => {\n"
                        "  return submitOrder('ABC');\n"
                        "});\n"
                    ),
                },
                Path(td),
            )
            (repo / "backend" / "api.py").write_text(
                "def create_order_record(sku: str, currency: str) -> dict:\n"
                "    bus.publish('order.created', namespace='prod')\n"
                "    return {'order_id': sku, 'total': 10, 'currency': currency}\n\n"
                "@app.post('/orders')\n"
                "def post_orders(sku: str):\n"
                "    return create_order_record(sku, 'USD')\n",
                encoding="utf-8",
            )
            commit_all(repo, "Add required currency parameter to create_order_record")

            analysis = engine.analyze_repository(
                str(repo), mode="base-head", base="HEAD~1", head="HEAD", use_cache=False
            )
            affected = {f.affected.qualname for f in analysis.findings()}
            # Python caller -> Endpoint -> TypeScript consumer -> TypeScript test!
            self.assertIn("backend.api.post_orders", affected)
            self.assertIn("POST /orders", affected)
            self.assertIn("web.client.submitOrder", affected)
            self.assertIn("web.checkout.test.submits_order", affected)
            # Event namespace bridge Python publish -> Event -> TS subscriber!
            self.assertIn("web.client.onOrderCreated", affected)
            # Contract-confirmed provenance preserved on CONSUMES_API edge
            consume_edges = [
                e for e in analysis.new_graph.edges.values() if e.kind is EdgeKind.CONSUMES_API
            ]
            self.assertTrue(consume_edges)
            self.assertEqual(consume_edges[0].meta.get("bridge_provenance"), "contract_confirmed")

    def test_multi_service_same_route_never_collides(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _polyglot_repo(
                {
                    ".butterfly/config.json": json.dumps(
                        {"schema_version": 1, "languages": ["python", "typescript"]}
                    ),
                    ".butterfly/services.json": json.dumps(
                        {
                            "services": [
                                {"name": "orders", "roots": ["services/orders"], "base_urls": ["/api/orders"]},
                                {"name": "billing", "roots": ["services/billing"], "base_urls": ["/api/billing"]},
                            ]
                        }
                    ),
                    "services/orders/app.py": (
                        "@app.get('/users')\n"
                        "def list_order_users():\n"
                        "    return ['o1']\n"
                    ),
                    "services/billing/app.py": (
                        "@app.get('/users')\n"
                        "def list_billing_users():\n"
                        "    return ['b1']\n"
                    ),
                    "frontend/orders_ui.ts": (
                        "export function fetchOrderUsers() {\n"
                        "  return fetch('/api/orders/users');\n"
                        "}\n"
                    ),
                    "frontend/billing_ui.ts": (
                        "export function fetchBillingUsers() {\n"
                        "  return fetch('/api/billing/users');\n"
                        "}\n"
                    ),
                    "frontend/ambiguous_ui.ts": (
                        "export function fetchAmbiguousUsers() {\n"
                        "  return fetch('/users');\n"
                        "}\n"
                    ),
                },
                Path(td),
            )
            # Change ONLY orders endpoint handler!
            (repo / "services" / "orders" / "app.py").write_text(
                "@app.get('/users')\n"
                "def list_order_users(active_only: bool = True):\n"
                "    return ['o1']\n",
                encoding="utf-8",
            )
            commit_all(repo, "Change orders /users signature")

            analysis = engine.analyze_repository(
                str(repo), mode="base-head", base="HEAD~1", head="HEAD", use_cache=False
            )
            affected = {f.affected.qualname for f in analysis.findings()}
            # Two separate scoped endpoints must exist (orders::GET /users vs billing::GET /users)
            ep_qualnames = {
                n.qualname for n in analysis.new_graph.nodes.values() if n.kind is NodeKind.ENDPOINT
            }
            self.assertIn("orders::GET /users", ep_qualnames)
            self.assertIn("billing::GET /users", ep_qualnames)

            # orders_ui MUST be affected; billing_ui MUST NOT collide or be affected!
            self.assertIn("orders::GET /users", affected)
            self.assertIn("frontend.orders_ui.fetchOrderUsers", affected)
            self.assertNotIn("frontend.billing_ui.fetchBillingUsers", affected)
            self.assertNotIn("billing::GET /users", affected)

            # Unscoped ambiguous fetch('/users') must stay ambiguous_endpoint, never silently bound!
            self.assertNotIn("frontend.ambiguous_ui.fetchAmbiguousUsers", affected)
            self.assertTrue(
                any(
                    u["category"] == "ambiguous_endpoint" and u["path"] == "frontend/ambiguous_ui.ts"
                    for u in analysis.build_new.unresolved
                )
            )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()

