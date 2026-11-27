"""Tests for architectural governance rules, baseline diffing, and evolution history."""

from __future__ import annotations

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from butterfly import cli
from butterfly.architecture import evaluate_architecture, load_architecture_spec, parse_architecture_spec
from butterfly.errors import ConfigError


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_repo(tmp: str) -> Path:
    repo = Path(tmp) / "arch_repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.com")
    return repo


class ArchitectureGovernanceTests(unittest.TestCase):
    def test_rejects_malformed_architecture_manifest(self) -> None:
        with self.assertRaises(ConfigError):
            parse_architecture_spec({"schema_version": 1, "unknown_key": True})
        with self.assertRaises(ConfigError):
            parse_architecture_spec({"schema_version": 1, "rules": [{"type": "invalid_rule"}]})
        with self.assertRaises(ConfigError):
            parse_architecture_spec({
                "schema_version": 1,
                "rules": [
                    {"id": "R1", "type": "no_cycles"},
                    {"id": "R1", "type": "no_cycles"},
                ],
            })

    def test_layers_forbid_cycles_public_api_critical_and_baseline_diff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(tmp)
            (repo / ".butterfly").mkdir()
            arch_manifest = {
                "schema_version": 1,
                "layers": [
                    {"name": "presentation", "module_prefix": ["app.web"]},
                    {"name": "domain", "module_prefix": ["app.domain"]},
                    {"name": "infra", "module_prefix": ["app.infra"]},
                ],
                "rules": [
                    {"id": "LAYER-ORDER", "type": "layer_order", "severity": "error"},
                    {
                        "id": "NO-INFRA-TO-WEB",
                        "type": "forbid_dependency",
                        "severity": "error",
                        "from": {"module_prefix": ["app.infra"]},
                        "to": {"module_prefix": ["app.web"]},
                    },
                    {
                        "id": "PUBLIC-DOMAIN-API",
                        "type": "public_api_only",
                        "severity": "warning",
                        "to": {"module_prefix": ["app.domain"]},
                    },
                    {"id": "ACYCLIC", "type": "no_cycles", "severity": "error"},
                    {
                        "id": "PROTECT-AUTH",
                        "type": "critical_module_guard",
                        "severity": "warning",
                        "to": {"module_prefix": ["app.domain.security"]},
                    },
                ],
            }
            (repo / ".butterfly" / "architecture.json").write_text(json.dumps(arch_manifest), encoding="utf-8")

            (repo / "app").mkdir()
            (repo / "app" / "__init__.py").write_text("", encoding="utf-8")
            (repo / "app" / "web").mkdir()
            (repo / "app" / "web" / "__init__.py").write_text("", encoding="utf-8")
            (repo / "app" / "domain").mkdir()
            (repo / "app" / "domain" / "__init__.py").write_text("", encoding="utf-8")
            (repo / "app" / "infra").mkdir()
            (repo / "app" / "infra" / "__init__.py").write_text("", encoding="utf-8")

            (repo / "app" / "domain" / "security.py").write_text(
                "def _secret_helper() -> str:\n    return 'x'\n\ndef verify() -> bool:\n    return True\n",
                encoding="utf-8",
            )
            (repo / "app" / "web" / "views.py").write_text(
                "from app.domain.security import verify\ndef endpoint() -> bool:\n    return verify()\n",
                encoding="utf-8",
            )
            # Pre-existing violation: infra already imports domain._secret_helper (existing warning)
            (repo / "app" / "infra" / "db.py").write_text(
                "from app.domain.security import _secret_helper\ndef save() -> str:\n    return _secret_helper()\n",
                encoding="utf-8",
            )
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "v1 baseline")

            # Commit 2: infra introduces NEW layer/forbid violation + cycle by calling app.web.views.endpoint!
            (repo / "app" / "domain" / "security.py").write_text(
                "from app.infra.db import save\n"
                "def _secret_helper() -> str:\n    return 'x'\n\n"
                "def verify() -> bool:\n"
                "    return bool(save())\n",
                encoding="utf-8",
            )
            (repo / "app" / "infra" / "db.py").write_text(
                "from app.domain.security import _secret_helper\n"
                "from app.web.views import endpoint\n"
                "def save() -> str:\n"
                "    endpoint()\n"
                "    return _secret_helper()\n",
                encoding="utf-8",
            )
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "v2 introduce new cycle and upward layer dependency")

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main([
                    "--path", str(repo), "architecture", "check",
                    "--base", "HEAD~1", "--head", "HEAD", "--format", "json",
                ])
            self.assertEqual(rc, cli.EXIT_POLICY)
            doc = json.loads(buf.getvalue())
            self.assertEqual(doc["verdict"], "FAIL")
            self.assertGreater(doc["summary"]["new_errors"], 0)
            self.assertGreater(doc["summary"]["existing"], 0)
            self.assertGreater(doc["summary"]["cycles"], 0)

            states_by_rule = {(v["rule_id"], v["state"]) for v in doc["violations"]}
            self.assertIn(("LAYER-ORDER", "new"), states_by_rule)
            self.assertIn(("NO-INFRA-TO-WEB", "new"), states_by_rule)
            self.assertIn(("ACYCLIC", "new"), states_by_rule)
            self.assertIn(("PUBLIC-DOMAIN-API", "existing"), states_by_rule)
            self.assertIn(("PROTECT-AUTH", "new"), states_by_rule)

            # Explain one violation by id
            vid = doc["violations"][0]["violation_id"]
            ebuf = io.StringIO()
            with redirect_stdout(ebuf):
                rc_exp = cli.main([
                    "--path", str(repo), "architecture", "explain", vid,
                    "--base", "HEAD~1", "--head", "HEAD", "--format", "json",
                ])
            self.assertEqual(rc_exp, cli.EXIT_OK)
            self.assertEqual(json.loads(ebuf.getvalue())["violation_id"], vid)


class EvolutionAndHistoryTests(unittest.TestCase):
    def test_evolution_trends_co_changes_and_symbol_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(tmp)
            (repo / "svc").mkdir()
            (repo / "svc" / "__init__.py").write_text("", encoding="utf-8")
            (repo / "svc" / "a.py").write_text(
                "def _id(x: int) -> int:\n    return x\n\ndef calc(x: int) -> int:\n    return _id(x)\n",
                encoding="utf-8",
            )
            (repo / "svc" / "b.py").write_text("def helper(x: int) -> int:\n    return x\n", encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "c1 base")

            (repo / "svc" / "a.py").write_text(
                "def _id(x: int) -> int:\n    return x\n\ndef calc(x: int) -> int:\n    return _id(x) + 1\n",
                encoding="utf-8",
            )
            (repo / "svc" / "b.py").write_text("def helper(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "c2 co-change a and b")

            (repo / "svc" / "a.py").write_text(
                "from svc.b import helper\ndef calc(x: int, y: int = 0) -> int:\n    return helper(x) + y\n",
                encoding="utf-8",
            )
            (repo / "svc" / "b.py").write_text("def helper(x: int) -> int:\n    return x + 2\n", encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "c3 add coupling and co-change")

            ebuf = io.StringIO()
            with redirect_stdout(ebuf):
                rc_e = cli.main(["--path", str(repo), "evolution", "--range", "HEAD", "--limit", "10", "--format", "json"])
            self.assertEqual(rc_e, cli.EXIT_OK)
            edoc = json.loads(ebuf.getvalue())
            self.assertEqual(edoc["commits_analyzed"], 3)
            self.assertEqual(edoc["timeline"][0]["cross_module_edges"], 0)
            self.assertGreater(edoc["trends"]["cross_module_edge_delta"], 0)
            self.assertTrue(edoc["co_change_correlations"])
            self.assertEqual(edoc["co_change_correlations"][0]["provenance"], "historical_correlation")

            hbuf = io.StringIO()
            with redirect_stdout(hbuf):
                rc_h = cli.main(["--path", str(repo), "history", "--symbol", "calc", "--format", "json"])
            self.assertEqual(rc_h, cli.EXIT_OK)
            hdoc = json.loads(hbuf.getvalue())
            self.assertEqual(hdoc["resolved_symbol"], "svc.a.calc")
            self.assertEqual(len(hdoc["change_events"]), 2)
            self.assertTrue(all(item["provenance"] == "historical_correlation" for item in hdoc["historical_co_changes"]))

    def test_architecture_service_isolation_strict_layers_resolved_and_errors(self) -> None:
        from butterfly.errors import GitError
        from butterfly.evolution import analyze_evolution, symbol_history
        from butterfly.model import Confidence, Edge, EdgeKind, Graph, Location, Node, NodeKind, Resolution

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Non-git directory triggers explicit GitError on evolution & history
            with self.assertRaises(GitError):
                analyze_evolution(str(root))
            with self.assertRaises(GitError):
                symbol_history(str(root), "foo")

            # Service isolation + strict adjacent layer + resolved violation diff + benign self-recursion
            g_old = Graph("old")
            g_new = Graph("new")
            for g in (g_old, g_new):
                g.add_node(Node("mod:web", NodeKind.MODULE, "web", "app.web.v", Location("app/web/v.py", 1), meta={"service": "s1"}))
                g.add_node(Node("mod:domain", NodeKind.MODULE, "domain", "app.domain.d", Location("app/domain/d.py", 1), meta={"service": "s1"}))
                g.add_node(Node("mod:infra", NodeKind.MODULE, "infra", "app.infra.i", Location("app/infra/i.py", 1), meta={"service": "s2"}))
                g.add_node(Node("fn:rec", NodeKind.FUNCTION, "rec", "app.domain.d.rec", Location("app/domain/d.py", 2), meta={"service": "s1"}))
                # Benign self-loop recursion must NOT trigger no_cycles
                g.add_edge(Edge("fn:rec", "fn:rec", EdgeKind.CALLS, "self_call", Resolution.RESOLVED, Confidence.STATIC))

            # Old graph has cross-service private coupling s1 -> s2 AND strict-layer skip web -> infra
            g_old.add_edge(Edge("mod:web", "mod:infra", EdgeKind.IMPORTS, "imp", Resolution.RESOLVED, Confidence.STATIC))
            # New graph resolves web -> infra, so violation state becomes "resolved"!
            g_new.add_edge(Edge("mod:web", "mod:domain", EdgeKind.IMPORTS, "imp", Resolution.RESOLVED, Confidence.STATIC))
            g_old.finalize()
            g_new.finalize()

            spec = parse_architecture_spec({
                "schema_version": 1,
                "layers": [
                    {"name": "web", "path_prefix": ["./app\\web"]},
                    {"name": "domain", "path_prefix": ["app/domain"]},
                    {"name": "infra", "path_prefix": ["app/infra"]},
                ],
                "rules": [
                    {"id": "ADJ", "type": "layer_order", "severity": "error", "params": {"strict_adjacent": True}},
                    {"id": "ISO", "type": "service_isolation", "severity": "error"},
                    {"id": "NO-CYC", "type": "no_cycles", "severity": "error"},
                ],
            })
            ev = evaluate_architecture(g_old, g_new, spec)
            self.assertEqual(ev["verdict"], "PASS")
            self.assertEqual(ev["summary"]["cycles"], 0)
            self.assertEqual(ev["summary"]["resolved"], 2)
            self.assertTrue(all(v["state"] == "resolved" for v in ev["resolved_violations"]))

            # Invalid selector keys, missing file returns empty ArchitectureSpec, corrupt JSON raises ConfigError
            empty_spec = load_architecture_spec(str(root))
            self.assertEqual(empty_spec.rules, [])
            with self.assertRaises(ConfigError):
                parse_architecture_spec({"schema_version": 1, "rules": [{"type": "no_cycles", "from": {"bad_sel": 1}}]})
            with self.assertRaises(ConfigError):
                parse_architecture_spec({"schema_version": 99})
            with self.assertRaises(ConfigError):
                parse_architecture_spec({"schema_version": 1, "rules": [{"type": "no_cycles", "severity": "fatal"}]})

            (root / ".butterfly").mkdir(exist_ok=True)
            (root / ".butterfly" / "architecture.json").write_text("{bad", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_architecture_spec(str(root))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()

