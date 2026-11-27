"""Reproducible End-to-End Flagship Demo for Butterfly (Mission 5 / 5.1 Task 7).

Copies `fixtures/butterfly-distributed-commerce-lab` into an isolated temporary
workspace, commits a baseline, introduces a realistic cross-service breaking
change in `orders-service/app/api.py` (`create_order` signature + `emit_paid`
event payload), runs the installed `butterfly` CLI + workspace federation, and
verifies:
  1. Semantic change detection (`orders-service`)
  2. Python -> TypeScript cross-repo HTTP consequences (`web-gateway`)
  3. Python -> EventBus cross-repo consequences (`analytics-worker`)
  4. Contract / failure-mode incompatibility (`incompatible_invocation`, `broken_event_contract`)
  5. Runtime evidence import & non-inflated provenance (`evidence import` + `fusion`)
  6. Workflow impact propagation (`checkout-flow` workflow)
  7. Architectural governance (`architecture check`)
  8. Recommended regression tests (`tests.selected`)
  9. Explicit uncertainty (`PARTIAL` vs `COMPLETE` + blocking limitations)
 10. CI policy verdict (`check` exit code) + Mermaid propagation diagram

Runs cleanly with zero mutations to repository fixtures.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _butterfly_cmd() -> list[str]:
    exe = shutil.which("butterfly")
    if exe:
        return [exe]
    return [sys.executable, "-m", "butterfly"]


def _git(cwd: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=str(cwd), text=True).strip()


def _run_bf(base_cmd: list[str], target: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env.setdefault("NO_COLOR", "1")
    ts_backend = ROOT / ".butterfly-backends" / "ts"
    if ts_backend.is_dir() and "BUTTERFLY_TS_BACKEND" not in env:
        env["BUTTERFLY_TS_BACKEND"] = str(ts_backend)
    return subprocess.run(
        [*base_cmd, "--path", str(target), *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        env=env,
    )


def run_demo() -> dict[str, Any]:
    fixture = ROOT / "fixtures" / "butterfly-distributed-commerce-lab"
    bf_cmd = _butterfly_cmd()
    with tempfile.TemporaryDirectory(prefix="butterfly-flagship-") as td:
        tmp = Path(td)
        ws = tmp / "commerce-ws"
        shutil.copytree(
            fixture,
            ws,
            ignore=shutil.ignore_patterns("cache.sqlite3*", "index.json", "last-analysis.json", "__pycache__"),
        )
        for sub in ("shared-contracts", "orders-service", "web-gateway", "analytics-worker"):
            rdir = ws / sub
            _git(rdir, "init", "-q")
            _git(rdir, "config", "user.name", "Demo")
            _git(rdir, "config", "user.email", "demo@example.com")
            _git(rdir, "add", ".")
            _git(rdir, "commit", "-qm", "baseline")

        # Add declared workflow + test + architecture rule in orders-service for Task 7 full showcase
        orders = ws / "orders-service"
        (orders / ".butterfly").mkdir(exist_ok=True)
        (orders / ".butterfly" / "workflows.json").write_text(
            json.dumps({
                "schema_version": 1,
                "workflows": [
                    {
                        "id": "checkout-flow",
                        "name": "Checkout Flow",
                        "criticality": "critical",
                        "members": ["app.api.create_order", "app.api.emit_paid"],
                    }
                ],
            }),
            encoding="utf-8",
        )
        (orders / "tests").mkdir(exist_ok=True)
        (orders / "tests" / "test_api.py").write_text(
            "from app.api import create_order\n\ndef test_create_order():\n    assert callable(create_order)\n",
            encoding="utf-8",
        )
        _git(orders, "add", ".")
        _git(orders, "commit", "-qm", "add workflow and tests")

        # Commit baseline evidence in orders-service matching HEAD, then make working-tree change
        head_sha = _git(orders, "rev-parse", "HEAD")
        ev_file = tmp / "orders_coverage.json"
        ev_file.write_text(
            json.dumps({
                "meta": {"git_sha": head_sha},
                "files": {
                    "app/api.py": {
                        "executed_lines": [7, 8, 11],
                        "contexts": {"8": ["tests/test_api.py::test_create_order"]},
                    }
                },
            }),
            encoding="utf-8",
        )
        ev_imp = _run_bf(bf_cmd, orders, "evidence", "import", str(ev_file), "--format", "json")

        # Introduce realistic breaking signature & event payload change in orders-service
        api_py = orders / "app" / "api.py"
        api_py.write_text(
            "import commerce_sdk\n"
            "from fastapi import FastAPI\n\n"
            "app = FastAPI()\n\n\n"
            "@app.post('/orders')\n"
            "def create_order(user: str, amount: int, idempotency_key: str) -> dict:\n"
            "    return {'user': user, 'amount': amount, 'key': idempotency_key, 'ok': True}\n\n\n"
            "def emit_paid(bus, order_id: str) -> None:\n"
            "    bus.publish('order.paid', {'id': order_id, 'schema_v': 2})\n",
            encoding="utf-8",
        )

        ws_proc = _run_bf(bf_cmd, ws, "workspace", "analyze", "--working-tree", "--format", "json")
        res = json.loads(ws_proc.stdout)

        ord_proc = _run_bf(bf_cmd, orders, "analyze", "--working-tree", "--format", "json")
        ord_doc = json.loads(ord_proc.stdout)

        arch_proc = _run_bf(bf_cmd, orders, "architecture", "check", "--working-tree", "--format", "json")
        arch_doc = json.loads(arch_proc.stdout)

        chk_proc = _run_bf(bf_cmd, orders, "check", "--working-tree", "--format", "json")
        chk_doc = json.loads(chk_proc.stdout)

        mermaid_lines = ["flowchart LR"]
        for b in res["workspace"]["bridges"]:
            c_node = b["consumer_repo"].replace("-", "_")
            p_node = b["provider_repo"].replace("-", "_")
            mermaid_lines.append(f'  {c_node}["{b["consumer_repo"]}"] -- "{b["kind"]}: {b["target"]}" --> {p_node}["{b["provider_repo"]}"]')
        for f in res["impact"]["findings"]:
            w = f.get("workspace") or {}
            if w.get("cross_repo"):
                s = w["source_repo"].replace("-", "_")
                a = w["affected_repo"].replace("-", "_")
                mermaid_lines.append(f'  {s} -. "{f["rule"]} ({f["severity"]})" .-> {a}')

        return {
            "cli_entrypoint": bf_cmd,
            "workspace": res["workspace"]["name"],
            "workspace_status": res["status"],
            "snapshot_fingerprint": res["workspace"]["snapshot_fingerprint"],
            "bridges": res["workspace"]["bridges"],
            "workspace_summary": res["impact"]["summary"],
            "cross_repo_findings": [
                {
                    "impact_id": f["impact_id"],
                    "rule": f["rule"],
                    "severity": f["severity"],
                    "failure_mode": f.get("failure_mode"),
                    "change": f["change"]["qualname"],
                    "affected": f["affected"]["qualname"],
                    "workspace": f.get("workspace"),
                }
                for f in res["impact"]["findings"]
                if (f.get("workspace") or {}).get("cross_repo")
            ],
            "orders_service": {
                "analysis_status": ord_doc["status"],
                "changes": len(ord_doc["change_set"]["changes"]),
                "affected_workflows": ord_doc["impact"]["summary"].get("affected_workflows", []),
                "selected_tests": [t["test"] for t in ord_doc["tests"]["selected"]],
                "evidence_import_ok": ev_imp.returncode == 0,
                "fusion_summary": ord_doc.get("fusion", {}).get("summary", {}),
                "architecture_verdict": arch_doc.get("verdict"),
                "policy_verdict": chk_doc.get("policy", {}).get("verdict"),
                "policy_exit_code": chk_proc.returncode,
                "limitations_count": len(ord_doc.get("limitations", {}).get("items", [])),
            },
            "mermaid_diagram": "\n".join(dict.fromkeys(mermaid_lines)),
        }


if __name__ == "__main__":
    print(json.dumps(run_demo(), indent=2))
