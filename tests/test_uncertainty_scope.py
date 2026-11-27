"""Impact-scoped uncertainty and strict policy tests (DEF-0008)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.support import ROOT, commit_all, run_git

from butterfly.config import TraversalPolicy
from butterfly.engine import analyze_repository


class ScopedUncertaintyTests(unittest.TestCase):
    def make_repo(self, files: dict[str, str]) -> Path:
        tmp = Path(tempfile.mkdtemp(prefix="butterfly-scope-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        for rel, content in files.items():
            path = tmp / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        run_git(tmp, "init", "-q")
        commit_all(tmp, "base")
        return tmp

    def commit_change(self, repo: Path, files: dict[str, str], message: str) -> None:
        for rel, content in files.items():
            path = repo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        commit_all(repo, message)

    def _cli(self, repo: Path, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-m", "butterfly", "--path", str(repo), *args],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )

    def test_case_a_isolated_resolved_change_with_disjoint_sql_unknown(self):
        repo = self.make_repo({
            "util_pkg/__init__.py": "",
            "util_pkg/fmt.py": (
                "def _private_pad(text):\n"
                "    return text.strip()\n\n"
                "def format_name(text):\n"
                "    return _private_pad(text)\n"
            ),
            "db_pkg/__init__.py": "",
            "db_pkg/legacy.py": (
                "def run_query(cursor, sql):\n"
                "    return cursor.execute(sql)\n"
            ),
        })
        self.commit_change(repo, {
            "util_pkg/fmt.py": (
                "def _private_pad(text):\n"
                "    return text.strip().lower()\n\n"
                "def format_name(text):\n"
                "    return _private_pad(text)\n"
            ),
        }, "edit isolated private helper")

        res_repo = analyze_repository(
            str(repo), mode="base-head", base="HEAD~1", head="HEAD",
            use_cache=False, scope="repository",
        )
        res_change = analyze_repository(
            str(repo), mode="base-head", base="HEAD~1", head="HEAD",
            use_cache=False, scope="change",
        )
        # Global completeness remains PARTIAL and visible in both scopes.
        self.assertEqual(res_repo.document["status"], "PARTIAL")
        self.assertEqual(res_change.document["status"], "PARTIAL")
        self.assertEqual(res_repo.policy["verdict"], "WARN")
        scope_doc = res_change.document["limitations"]["scope"]
        self.assertEqual(scope_doc["change_status"], "COMPLETE")
        self.assertGreaterEqual(scope_doc["out_of_scope_count"], 1)
        self.assertEqual(scope_doc["exclusions"][0]["rule"], "SCOPE-DISJOINT-SQL-LAYER")
        self.assertEqual(res_change.policy["verdict"], "PASS")
        self.assertIn("not proof of repository-wide safety", res_change.policy["note"])

        # CLI: --strict (default repository) exits 4; --strict --scope change exits 0
        strict_repo = self._cli(repo, "check", "--base", "HEAD~1", "--head", "HEAD", "--strict")
        self.assertEqual(strict_repo.returncode, 4)
        strict_change = self._cli(
            repo, "check", "--base", "HEAD~1", "--head", "HEAD", "--strict", "--scope", "change",
        )
        self.assertEqual(strict_change.returncode, 0)

    def test_case_b_dynamic_invocation_could_target_changed_symbol(self):
        repo = self.make_repo({
            "pkg/__init__.py": "",
            "pkg/handlers.py": "def handle_order(order_id):\n    return order_id\n",
            "pkg/dispatch.py": (
                "from pkg import handlers\n\n"
                "def call_by_name(name, order_id):\n"
                "    fn = getattr(handlers, name)\n"
                "    return fn(order_id)\n"
            ),
        })
        self.commit_change(repo, {
            "pkg/handlers.py": "def handle_order(order_id, currency='USD'):\n    return order_id\n",
        }, "change handler signature")

        strict_change = self._cli(
            repo, "check", "--base", "HEAD~1", "--head", "HEAD",
            "--strict", "--scope", "change", "--format", "json",
        )
        self.assertEqual(strict_change.returncode, 4)
        doc = json.loads(strict_change.stdout)
        self.assertEqual(doc["limitations"]["scope"]["change_status"], "PARTIAL")
        self.assertGreaterEqual(doc["limitations"]["scope"]["potentially_relevant_count"], 1)

    def test_case_c_changed_public_function_with_unbounded_plugin_system(self):
        repo = self.make_repo({
            "app/__init__.py": "",
            "app/billing.py": "def charge_customer(amount):\n    return amount\n",
            "plugins/__init__.py": "",
            "plugins/loader.py": (
                "import importlib\n\n"
                "def run_plugin(mod_name, fn_name):\n"
                "    mod = importlib.import_module(mod_name)\n"
                "    return getattr(mod, fn_name)()\n"
            ),
        })
        self.commit_change(repo, {
            "app/billing.py": "def charge_customer(amount, tax=0):\n    return amount + tax\n",
        }, "change public billing function")

        res = analyze_repository(
            str(repo), mode="base-head", base="HEAD~1", head="HEAD",
            use_cache=False, scope="change",
        )
        scope_doc = res.document["limitations"]["scope"]
        self.assertEqual(scope_doc["change_status"], "PARTIAL")
        self.assertTrue(any(i["rule"] == "SCOPE-UNBOUNDED-DYNAMIC" for i in scope_doc["items"]))
        strict_change = self._cli(
            repo, "check", "--base", "HEAD~1", "--head", "HEAD", "--strict", "--scope", "change",
        )
        self.assertEqual(strict_change.returncode, 4)

    def test_case_d_bounded_unknown_in_unrelated_package_excluded_with_evidence(self):
        repo = self.make_repo({
            "core/__init__.py": "",
            "core/math_utils.py": (
                "def add(a, b):\n"
                "    return a + b\n"
            ),
            "legacy/__init__.py": "",
            "legacy/broken_import.py": (
                "from legacy.missing_submod import old_fn\n\n"
                "def run_old():\n"
                "    return old_fn()\n"
            ),
        })
        self.commit_change(repo, {
            "core/math_utils.py": (
                "def add(a, b):\n"
                "    return int(a) + int(b)\n"
            ),
        }, "update core math")

        res = analyze_repository(
            str(repo), mode="base-head", base="HEAD~1", head="HEAD",
            use_cache=False, scope="change",
        )
        self.assertEqual(res.document["status"], "PARTIAL")
        scope_doc = res.document["limitations"]["scope"]
        self.assertEqual(scope_doc["change_status"], "COMPLETE")
        self.assertEqual(scope_doc["exclusions"][0]["rule"], "SCOPE-DISJOINT-PACKAGE")
        self.assertIn("legacy", scope_doc["exclusions"][0]["evidence"])
        self.assertEqual(res.policy["verdict"], "PASS")

    def test_case_e_budget_exhausted_never_passes_strict_change_scope(self):
        repo = self.make_repo({
            "pkg/__init__.py": "",
            "pkg/a.py": "def leaf(x):\n    return x\n",
            "pkg/b.py": "from pkg.a import leaf\ndef b1(x):\n    return leaf(x)\n",
            "pkg/c.py": "from pkg.b import b1\ndef c1(x):\n    return b1(x)\n",
        })
        self.commit_change(repo, {
            "pkg/a.py": "def leaf(x, y=1):\n    return x + y\n",
        }, "signature change")

        res = analyze_repository(
            str(repo), mode="base-head", base="HEAD~1", head="HEAD",
            use_cache=False,
            traversal=TraversalPolicy(max_depth=8, max_nodes=1, max_findings=500),
            scope="change",
        )
        self.assertTrue(res.document["impact"]["truncated"])
        self.assertEqual(res.document["limitations"]["scope"]["change_status"], "PARTIAL")
        self.assertTrue(any(i["rule"] == "SCOPE-TRUNCATION" for i in res.document["limitations"]["scope"]["items"]))

    def test_case_f_disappeared_old_snapshot_unknown_remains_relevant(self):
        repo = self.make_repo({
            "pkg/__init__.py": "",
            "pkg/service.py": "def target():\n    return 1\n",
            "pkg/caller.py": (
                "from pkg.missing_old import ghost\n\n"
                "def run():\n"
                "    return ghost()\n"
            ),
        })
        self.commit_change(repo, {
            "pkg/caller.py": (
                "from pkg.service import target\n\n"
                "def run():\n"
                "    return target()\n"
            ),
        }, "replace missing import with target call")

        res = analyze_repository(
            str(repo), mode="base-head", base="HEAD~1", head="HEAD",
            use_cache=False, scope="change",
        )
        scope_doc = res.document["limitations"]["scope"]
        self.assertEqual(scope_doc["change_status"], "PARTIAL")
        self.assertTrue(
            any(i["snapshot"] == "old" and i["rule"] == "SCOPE-HISTORICAL-UNCERTAINTY"
                for i in scope_doc["items"])
        )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
