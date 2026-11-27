"""Tests for multi-repository workspace federation and cross-repo propagation."""

from __future__ import annotations

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from butterfly import cli
from butterfly.errors import ConfigError
from butterfly.workspace import analyze_workspace, load_workspace_manifest


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_git_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init")
    _git(path, "config", "user.name", "Test")
    _git(path, "config", "user.email", "test@example.com")


class WorkspaceFederationTests(unittest.TestCase):
    def test_manifest_rejects_path_traversal_and_invalid_entries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mf = root / ".butterfly-workspace.json"
            mf.write_text(
                json.dumps({
                    "schema_version": 1,
                    "name": "bad-ws",
                    "repositories": [
                        {"id": "escape", "path": "../outside", "role": "service"}
                    ],
                }),
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                load_workspace_manifest(str(root))

            mf.write_text(
                json.dumps({
                    "schema_version": 1,
                    "name": "bad-dep",
                    "repositories": [
                        {"id": "a", "path": "a", "depends_on": ["nonexistent"]}
                    ],
                }),
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                load_workspace_manifest(str(root))

    def test_cross_repo_endpoint_event_and_package_propagation_and_partial_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws_root = Path(tmp) / "multi"
            ws_root.mkdir()

            # Repo 1: shared Python SDK library defining validate_token
            sdk = ws_root / "auth-sdk"
            _init_git_repo(sdk)
            (sdk / "pyproject.toml").write_text(
                '[project]\nname = "auth_sdk"\nversion = "0.1.0"\n',
                encoding="utf-8",
            )
            (sdk / "auth_sdk").mkdir()
            (sdk / "auth_sdk" / "__init__.py").write_text("", encoding="utf-8")
            (sdk / "auth_sdk" / "tokens.py").write_text(
                "def verify(tok: str) -> bool:\n    return bool(tok)\n",
                encoding="utf-8",
            )
            _git(sdk, "add", ".")
            _git(sdk, "commit", "-m", "sdk v1")

            # Repo 2: orders-service (FastAPI endpoint POST /orders + event publisher + consumes auth_sdk)
            orders = ws_root / "orders-service"
            _init_git_repo(orders)
            (orders / "app").mkdir()
            (orders / "app" / "__init__.py").write_text("", encoding="utf-8")
            (orders / "app" / "routes.py").write_text(
                "import auth_sdk\n"
                "from fastapi import FastAPI\n"
                "app = FastAPI()\n"
                "@app.post('/orders')\n"
                "def create_order(user: str) -> dict:\n"
                "    return {'ok': bool(user)}\n",
                encoding="utf-8",
            )
            (orders / "app" / "events.py").write_text(
                "def publish_order_created(bus, order_id: str) -> None:\n"
                "    bus.publish('order.created', {'id': order_id})\n",
                encoding="utf-8",
            )
            _git(orders, "add", ".")
            _git(orders, "commit", "-m", "orders v1")

            # Repo 3: web-gateway (same module/handler naming 'app.routes.create_order' to prove ZERO collision!)
            gateway = ws_root / "web-gateway"
            _init_git_repo(gateway)
            (gateway / "app").mkdir()
            (gateway / "app" / "__init__.py").write_text("", encoding="utf-8")
            (gateway / "app" / "routes.py").write_text(
                "import requests\n"
                "def create_order(user: str) -> dict:\n"
                "    return requests.post('http://orders/orders', json={'user': user}).json()\n",
                encoding="utf-8",
            )
            _git(gateway, "add", ".")
            _git(gateway, "commit", "-m", "gateway v1")

            # Repo 4: billing-worker (subscribes to 'order.created')
            billing = ws_root / "billing-worker"
            _init_git_repo(billing)
            (billing / "worker").mkdir()
            (billing / "worker" / "__init__.py").write_text("", encoding="utf-8")
            (billing / "worker" / "consumer.py").write_text(
                "def setup_handlers(bus) -> None:\n"
                "    bus.subscribe('order.created', handle_order)\n\n"
                "def handle_order(evt) -> None:\n"
                "    pass\n",
                encoding="utf-8",
            )
            _git(billing, "add", ".")
            _git(billing, "commit", "-m", "billing v1")

            # Workspace manifest with identical symbol paths and explicit service base URLs
            manifest = {
                "schema_version": 1,
                "name": "commerce-federation",
                "repositories": [
                    {"id": "auth-sdk", "path": "auth-sdk", "role": "library", "required": True},
                    {
                        "id": "orders-service",
                        "path": "orders-service",
                        "role": "service",
                        "service": "orders",
                        "base_urls": ["http://orders"],
                        "required": True,
                    },
                    {"id": "web-gateway", "path": "web-gateway", "role": "gateway", "required": True},
                    {"id": "billing-worker", "path": "billing-worker", "role": "worker", "required": True},
                ],
                "contracts": [
                    {
                        "provider": "orders-service",
                        "consumer": "web-gateway",
                        "protocol": "http",
                        "target": "POST /orders",
                    }
                ],
            }
            (ws_root / ".butterfly-workspace.json").write_text(json.dumps(manifest), encoding="utf-8")

            # Working-tree signature change in orders-service /orders endpoint AND body change in publisher
            (orders / "app" / "routes.py").write_text(
                "import auth_sdk\n"
                "from fastapi import FastAPI\n"
                "app = FastAPI()\n"
                "@app.post('/orders')\n"
                "def create_order(user: str, tenant_id: str) -> dict:\n"
                "    return {'ok': bool(user and tenant_id)}\n",
                encoding="utf-8",
            )
            (orders / "app" / "events.py").write_text(
                "def publish_order_created(bus, order_id: str) -> None:\n"
                "    bus.publish('order.created', {'id': order_id, 'v': 2})\n",
                encoding="utf-8",
            )

            res = analyze_workspace(str(ws_root), mode="working-tree", use_cache=True)
            res.pop("_graph_new", None)
            self.assertGreater(res["impact"]["summary"]["cross_repo_bridges"], 0)
            self.assertGreater(res["impact"]["summary"]["cross_repo_findings"], 0)

            affected_qns = {f["affected"]["qualname"] for f in res["impact"]["findings"]}
            # Gateway HTTP consumer and Billing event subscriber are both reached cleanly across repos!
            self.assertIn("web-gateway::app.routes.create_order", affected_qns)
            self.assertIn("billing-worker::worker.consumer.setup_handlers", affected_qns)

            # Verify CLI workspace status / validate / graph / analyze + missing required repo PARTIAL exits 4 under --strict
            out_buf = io.StringIO()
            with redirect_stdout(out_buf):
                rc_st = cli.main(["--path", str(ws_root), "workspace", "status", "--format", "json"])
            self.assertEqual(rc_st, cli.EXIT_OK)
            self.assertEqual(json.loads(out_buf.getvalue())["status"], "READY")

            out_gr = io.StringIO()
            with redirect_stdout(out_gr):
                rc_gr = cli.main(["--path", str(ws_root), "workspace", "graph", "--format", "json"])
            self.assertEqual(rc_gr, cli.EXIT_OK)
            gdoc = json.loads(out_gr.getvalue())
            self.assertIn("nodes", gdoc)

            # Add missing required repo -> PARTIAL status -> --strict exits 4!
            manifest["repositories"].append({"id": "missing-svc", "path": "missing-svc", "required": True})
            (ws_root / ".butterfly-workspace.json").write_text(json.dumps(manifest), encoding="utf-8")
            rc_strict = cli.main(["--path", str(ws_root), "workspace", "analyze", "--strict", "--format", "json"])
            self.assertEqual(rc_strict, cli.EXIT_INCOMPLETE)

    def test_workspace_validation_optional_repo_ambiguous_bridges_and_init(self) -> None:
        from butterfly.workspace import parse_workspace_manifest, workspace_status, write_workspace_manifest

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "ws"
            ws.mkdir()

            # Negative validation checks
            for bad in [
                [],
                {"schema_version": 1, "bad_key": 1, "repositories": [{"id": "a", "path": "a"}]},
                {"schema_version": 99, "repositories": [{"id": "a", "path": "a"}]},
                {"schema_version": 1, "repositories": []},
                {"schema_version": 1, "repositories": ["not_obj"]},
                {"schema_version": 1, "repositories": [{"id": "a", "path": "a", "extra": 1}]},
                {"schema_version": 1, "repositories": [{"id": "bad id!", "path": "a"}]},
                {"schema_version": 1, "repositories": [{"id": "a", "path": "a"}, {"id": "a", "path": "b"}]},
                {"schema_version": 1, "repositories": [{"id": "a", "path": ""}]},
                {"schema_version": 1, "repositories": [{"id": "a", "path": "/abs/path"}]},
                {"schema_version": 1, "repositories": [{"id": "a", "path": "a", "role": "bad_role"}]},
                {"schema_version": 1, "repositories": [{"id": "a", "path": "a", "depends_on": ["a"]}]},
                {"schema_version": 1, "repositories": [{"id": "a", "path": "a"}], "contracts": ["bad"]},
                {"schema_version": 1, "repositories": [{"id": "a", "path": "a"}], "contracts": [{"provider": "a", "consumer": "missing", "target": "x"}]},
                {"schema_version": 1, "repositories": [{"id": "a", "path": "a"}], "contracts": [{"provider": "a", "consumer": "a", "target": ""}]},
            ]:
                with self.assertRaises(ConfigError):
                    parse_workspace_manifest(bad, str(ws), str(ws / ".butterfly-workspace.json"))

            # Multi-repo ambiguity scenarios:
            # 1) optional missing repo does not force PARTIAL
            # 2) two repos declare same package 'dup_pkg' -> ambiguous_package_owner
            # 3) two services expose 'GET /items' -> ambiguous_cross_repo_endpoint
            r1 = ws / "svc-a"
            r2 = ws / "svc-b"
            r3 = ws / "consumer"
            for r in (r1, r2, r3):
                _init_git_repo(r)

            for svc_dir in (r1, r2):
                (svc_dir / "pyproject.toml").write_text('[project]\nname = "dup_pkg"\n', encoding="utf-8")
                (svc_dir / "dup_pkg").mkdir()
                (svc_dir / "dup_pkg" / "__init__.py").write_text("", encoding="utf-8")
                (svc_dir / "dup_pkg" / "api.py").write_text(
                    "from fastapi import FastAPI\napp = FastAPI()\n@app.get('/items')\ndef get_items(): return []\n",
                    encoding="utf-8",
                )
                _git(svc_dir, "add", ".")
                _git(svc_dir, "commit", "-m", "init")

            (r3 / "client.py").write_text(
                "import dup_pkg\nimport requests\ndef fetch():\n    return requests.get('/items').json()\n",
                encoding="utf-8",
            )
            _git(r3, "add", ".")
            _git(r3, "commit", "-m", "init")

            manifest = {
                "schema_version": 1,
                "name": "ambig-ws",
                "repositories": [
                    {"id": "svc-a", "path": "svc-a", "role": "service", "required": True},
                    {"id": "svc-b", "path": "svc-b", "role": "service", "required": True},
                    {"id": "consumer", "path": "consumer", "role": "service", "required": True},
                    {"id": "opt-analytics", "path": "opt-analytics", "role": "worker", "required": False},
                ],
            }
            (ws / ".butterfly-workspace.json").write_text(json.dumps(manifest), encoding="utf-8")
            st = workspace_status(str(ws))
            self.assertEqual(st["status"], "READY")
            opt_row = next(r for r in st["repositories"] if r["id"] == "opt-analytics")
            self.assertEqual(opt_row["state"], "missing_optional")

            res = analyze_workspace(str(ws), mode="working-tree", use_cache=False)
            res.pop("_graph_new", None)
            self.assertEqual(res["status"], "PARTIAL")
            codes = {item["code"] for item in res["limitations"]}
            self.assertIn("WORKSPACE_MISSING_OPTIONAL_REPO", codes)
            self.assertTrue(any("ambiguous_package_owner" in t for t in res["tests"]["triggers"]))

            # write_workspace_manifest auto-discovery & CLI workspace init/validate
            auto_ws = Path(tmp) / "auto_ws"
            auto_ws.mkdir()
            _init_git_repo(auto_ws / "svc1")
            (auto_ws / "svc1" / "m.py").write_text("x = 1\n", encoding="utf-8")
            _git(auto_ws / "svc1", "add", ".")
            _git(auto_ws / "svc1", "commit", "-m", "init")
            written = write_workspace_manifest(str(auto_ws), overwrite=False)
            self.assertTrue(Path(written).exists())
            self.assertEqual(cli.main(["--path", str(auto_ws), "workspace", "validate", "--format", "json"]), cli.EXIT_OK)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()

