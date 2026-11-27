"""End-to-end tests on the distributed multi-repo polyglot commerce acceptance fixture."""

from __future__ import annotations

import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from butterfly import cli
from butterfly.evidence import import_evidence
from butterfly.workspace import analyze_workspace


FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "butterfly-distributed-commerce-lab"


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _force_rm(path: Path) -> None:
    def _on_exc(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_on_exc)
    else:
        shutil.rmtree(path, onerror=_on_exc)


class DistributedCommerceLabTests(unittest.TestCase):
    def test_distributed_polyglot_propagation_architecture_evidence_and_partial_gate(self) -> None:
        ws_root = Path(tempfile.mkdtemp(prefix="butterfly-dlab-"))
        try:
            shutil.copytree(FIXTURE_DIR, ws_root, dirs_exist_ok=True)

            # Initialize independent Git history per workspace repository
            for rid in ("shared-contracts", "orders-service", "web-gateway", "analytics-worker"):
                repo = ws_root / rid
                _git(repo, "init")
                _git(repo, "config", "user.name", "Lab")
                _git(repo, "config", "user.email", "lab@example.com")
                _git(repo, "add", ".")
                _git(repo, "commit", "-m", f"init {rid}")

            # Scenario A: Python signature change in orders-service crosses REST boundary into TS web-gateway
            # AND body change in orders-service event crosses EventBus into analytics-worker!
            api_py = ws_root / "orders-service" / "app" / "api.py"
            api_py.write_text(
                "import commerce_sdk\n"
                "from fastapi import FastAPI\n\n"
                "app = FastAPI()\n\n\n"
                "@app.post('/orders')\n"
                "def create_order(user: str, amount: int, currency: str) -> dict:\n"
                "    return {'user': user, 'amount': amount, 'currency': currency, 'ok': True}\n\n\n"
                "def emit_paid(bus, order_id: str) -> None:\n"
                "    bus.publish('order.paid', {'id': order_id, 'status': 'settled'})\n",
                encoding="utf-8",
            )

            res = analyze_workspace(str(ws_root), mode="working-tree", use_cache=True)
            res.pop("_graph_new", None)
            affected = {f["affected"]["qualname"] for f in res["impact"]["findings"]}
            self.assertIn("web-gateway::src.checkout.submitCheckout", affected)
            self.assertIn("analytics-worker::worker.metrics.register", affected)
            self.assertGreaterEqual(res["impact"]["summary"]["cross_repo_findings"], 2)

            # Scenario B: Incremental cached workspace == uncached workspace determinism
            res_uncached = analyze_workspace(str(ws_root), mode="working-tree", use_cache=False)
            self.assertEqual(
                [f["impact_id"] for f in res["impact"]["findings"]],
                [f["impact_id"] for f in res_uncached["impact"]["findings"]],
            )

            # Scenario C: Analytics-worker architecture check + missing optional repo vs required repo PARTIAL
            rc_arch = cli.main(["--path", str(ws_root / "analytics-worker"), "architecture", "check", "--format", "json"])
            self.assertEqual(rc_arch, cli.EXIT_OK)

            # Remove required web-gateway -> PARTIAL exits 4 under --strict
            _force_rm(ws_root / "web-gateway")
            rc_strict = cli.main(["--path", str(ws_root), "workspace", "analyze", "--strict", "--format", "json"])
            self.assertEqual(rc_strict, cli.EXIT_INCOMPLETE)

            # Scenario D: Evidence import & stale protection inside orders-service
            old_sha = _git(ws_root / "orders-service", "rev-parse", "HEAD")
            _git(ws_root / "orders-service", "add", ".")
            _git(ws_root / "orders-service", "commit", "-m", "v2 orders")
            stale_ev = {
                "schema_version": 1,
                "source_kind": "runtime_observed",
                "snapshot": {"git_sha": old_sha},
                "records": [{"kind": "call", "src": "orders.edge", "dst": "app.api.create_order"}],
            }
            ev_path = ws_root / "stale_orders.json"
            ev_path.write_text(json.dumps(stale_ev), encoding="utf-8")
            import_evidence(str(ws_root / "orders-service"), str(ev_path), persist=True)

            abuf = io.StringIO()
            with redirect_stdout(abuf):
                rc_an = cli.main([
                    "--path", str(ws_root / "orders-service"), "analyze",
                    "--base", "HEAD~1", "--head", "HEAD", "--format", "json",
                ])
            self.assertEqual(rc_an, cli.EXIT_OK)
            adoc = json.loads(abuf.getvalue())
            self.assertEqual(adoc["evidence"]["excluded_count"], 1)
            self.assertEqual(adoc["fusion"]["excluded_artifacts"][0]["compatibility"], "STALE")
        finally:
            _force_rm(ws_root)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()

