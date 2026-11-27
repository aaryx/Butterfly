"""End-to-end verification of Butterfly's 12 core Developer Journeys (Phase 12)."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from butterfly import cli
from tests.support import commit_all, run_git


def _run_cli(repo: Path, *argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = cli.main(["--path", str(repo), *argv])
    return rc, out.getvalue(), err.getvalue()


class DeveloperJourneysTests(unittest.TestCase):
    def test_journeys_1_to_10_single_and_polyglot_repos(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "app"
            repo.mkdir()
            run_git(repo, "init", "-q")
            run_git(repo, "config", "user.name", "Dev")
            run_git(repo, "config", "user.email", "dev@example.com")

            (repo / "pkg").mkdir()
            (repo / "pkg" / "__init__.py").write_text("", encoding="utf-8")
            (repo / "pkg" / "pricing.py").write_text(
                "def tax(amount: int) -> int:\n    return amount // 10\n",
                encoding="utf-8",
            )
            (repo / "pkg" / "checkout.py").write_text(
                "from pkg.pricing import tax\n\ndef total(x: int) -> int:\n    return x + tax(x)\n",
                encoding="utf-8",
            )
            (repo / "pkg" / "noisy_dyn.py").write_text(
                "def dyn(name: str) -> int:\n    return globals()[name]()\n",
                encoding="utf-8",
            )
            (repo / "tests").mkdir()
            (repo / "tests" / "test_checkout.py").write_text(
                "from pkg.checkout import total\n\ndef test_total():\n    assert total(10) >= 10\n",
                encoding="utf-8",
            )
            run_git(repo, "add", ".")
            commit_all(repo, "base")

            # Journey 1: Onboarding (init -> doctor -> index -> status)
            for cmd in (("init",), ("doctor",), ("index", "--format", "json"), ("status",)):
                rc, _, err = _run_cli(repo, *cmd)
                self.assertEqual(rc, cli.EXIT_OK, f"{cmd}: {err}")

            # Journey 2 & 3: Working-tree breaking edit + diff + explain + strict gate + strict-warn
            (repo / "pkg" / "pricing.py").write_text(
                "API_KEY = 'sk_test_1234567890abcdef123456'\ndef tax(amount: int, rate: int = 10) -> int:\n    return (amount * rate) // 100\n",
                encoding="utf-8",
            )
            rc, out, err = _run_cli(repo, "analyze", "--working-tree", "--format", "json")
            self.assertEqual(rc, cli.EXIT_OK, err)
            doc = json.loads(out)
            self.assertEqual(doc["status"], "COMPLETE")
            fid = doc["impact"]["findings"][0]["impact_id"]

            rc_exp, out_exp, _ = _run_cli(repo, "explain", fid)
            self.assertEqual(rc_exp, cli.EXIT_OK)
            self.assertIn(fid, out_exp)

            # Policy WARN escalated via --strict-warn exits 1!
            (repo / ".butterfly" / "policy.json").write_text(
                json.dumps({
                    "schema_version": 1,
                    "unknown_handling": "warn",
                    "rules": [{"id": "SCALE-SMALL", "type": "max_affected_entities", "verdict": "warn", "params": {"max_entities": 0}}],
                }),
                encoding="utf-8",
            )
            rc_sw, _, _ = _run_cli(repo, "policy", "check", "--working-tree", "--strict-warn")
            self.assertEqual(rc_sw, cli.EXIT_POLICY)

            # Journey 4: Dynamic unresolved in noisy_dyn triggers strict exit 4
            (repo / "pkg" / "noisy_dyn.py").write_text(
                "import importlib\ndef dyn(name: str):\n    return importlib.import_module(name)\n",
                encoding="utf-8",
            )
            rc_inc, _, _ = _run_cli(repo, "check", "--working-tree", "--strict")
            self.assertEqual(rc_inc, cli.EXIT_INCOMPLETE)

            # Revert noisy_dyn, commit pricing change for Journeys 5-8 & 10
            (repo / "pkg" / "noisy_dyn.py").write_text(
                "def dyn(name: str) -> int:\n    return len(name)\n",
                encoding="utf-8",
            )
            commit_all(repo, "update pricing")

            # Journey 5: Counterfactual patch & A/B compare
            p1 = root / "p1.diff"
            p2 = root / "p2.diff"
            p1.write_text("--- a/pkg/pricing.py\n+++ b/pkg/pricing.py\n@@ -1,3 +1,3 @@\n API_KEY = 'sk_test_1234567890abcdef123456'\n-def tax(amount: int, rate: int = 10) -> int:\n+def tax(amount: int, rate: int = 12, rounding: bool = True) -> int:\n     return (amount * rate) // 100\n", encoding="utf-8")
            p2.write_text("--- a/pkg/pricing.py\n+++ b/pkg/pricing.py\n@@ -1,3 +1,3 @@\n API_KEY = 'sk_test_1234567890abcdef123456'\n-def tax(amount: int, rate: int = 10) -> int:\n+def tax(amount: int, mode: str = 'std') -> int:\n     return (amount * rate) // 100\n", encoding="utf-8")
            rc_cmp, out_cmp, err_cmp = _run_cli(repo, "compare", "--base", "HEAD", "--left", str(p1), "--right", str(p2), "--format", "json")
            self.assertEqual(rc_cmp, cli.EXIT_OK, err_cmp)
            self.assertIn("diff", json.loads(out_cmp))

            # Journey 6 & 7: Impact graph + DOT + Tests full-suite trigger
            self.assertEqual(_run_cli(repo, "impact", "--symbol", "pkg.pricing.tax")[0], cli.EXIT_OK)
            self.assertEqual(_run_cli(repo, "graph", "--format", "dot")[0], cli.EXIT_OK)
            rc_t, out_t, _ = _run_cli(repo, "tests", "--base", "HEAD~1", "--head", "HEAD", "--format", "json")
            self.assertEqual(rc_t, cli.EXIT_OK)
            self.assertGreaterEqual(json.loads(out_t)["selected_count"], 1)

            # Journey 8: Evidence slice redacts API key material cleanly
            rc_sl, out_sl, _ = _run_cli(repo, "slice", fid, "--include-source", "--format", "json")
            self.assertEqual(rc_sl, cli.EXIT_OK)
            self.assertNotIn("sk_test_1234567890abcdef123456", out_sl)

            # Journey 9: Backend status/doctor report
            rc_bk, out_bk, _ = _run_cli(repo, "backend", "doctor", "typescript", "--format", "json")
            self.assertEqual(rc_bk, cli.EXIT_OK)
            self.assertTrue(json.loads(out_bk)["adapters"]["typescript"]["availability"]["available"])

            # Journey 10: Evidence lifecycle validate -> import (matched + stale) -> analyze -> clear
            head_sha = run_git(repo, "rev-parse", "HEAD")
            ev_ok = root / "cov_ok.json"
            ev_ok.write_text(json.dumps({
                "meta": {"git_sha": head_sha},
                "files": {"pkg/checkout.py": {"executed_lines": [3, 4], "contexts": {"4": ["tests/test_checkout.py::test_total"]}}},
            }), encoding="utf-8")
            self.assertEqual(_run_cli(repo, "evidence", "validate", str(ev_ok))[0], cli.EXIT_OK)
            self.assertEqual(_run_cli(repo, "evidence", "import", str(ev_ok))[0], cli.EXIT_OK)
            self.assertEqual(_run_cli(repo, "evidence", "status")[0], cli.EXIT_OK)
            rc_fa, out_fa, _ = _run_cli(repo, "analyze", "--base", "HEAD~1", "--head", "HEAD", "--format", "json")
            self.assertEqual(rc_fa, cli.EXIT_OK)
            self.assertGreaterEqual(json.loads(out_fa)["fusion"]["summary"]["active_artifacts"], 1)
            self.assertEqual(_run_cli(repo, "evidence", "clear")[0], cli.EXIT_OK)

    def test_journeys_11_and_12_workspace_architecture_and_evolution(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "ws"
            ws.mkdir()
            svc = ws / "svc"
            svc.mkdir()
            run_git(svc, "init", "-q")
            run_git(svc, "config", "user.name", "Dev")
            run_git(svc, "config", "user.email", "dev@example.com")
            (svc / "mod.py").write_text("def a():\n    return 1\n", encoding="utf-8")
            (svc / ".butterfly").mkdir()
            (svc / ".butterfly" / "architecture.json").write_text(
                json.dumps({"schema_version": 1, "rules": [{"id": "NO-CYC", "type": "no_cycles"}]}),
                encoding="utf-8",
            )
            run_git(svc, "add", ".")
            commit_all(svc, "v1")
            (svc / "mod.py").write_text("def a(x: int = 1):\n    return x + 1\n", encoding="utf-8")
            commit_all(svc, "v2")

            # Journey 11: workspace init -> validate -> status -> graph -> analyze
            for args in (
                ("workspace", "init"),
                ("workspace", "validate"),
                ("workspace", "status"),
                ("workspace", "graph", "--format", "dot"),
                ("workspace", "analyze"),
            ):
                rc, _, err = _run_cli(ws, *args)
                self.assertEqual(rc, cli.EXIT_OK, f"{args}: {err}")

            # Journey 12: architecture check + evolution + history human & json
            self.assertEqual(_run_cli(svc, "architecture", "check", "--base", "HEAD~1", "--head", "HEAD")[0], cli.EXIT_OK)
            self.assertEqual(_run_cli(svc, "evolution")[0], cli.EXIT_OK)
            self.assertEqual(_run_cli(svc, "history", "--symbol", "mod.a")[0], cli.EXIT_OK)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
