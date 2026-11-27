"""Simulated local PR/CI workflows: shallow clones, missing base, dirty trees, and strict gates (Phase 13)."""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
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


class CiAndPrSimulationTests(unittest.TestCase):
    def test_shallow_clone_missing_base_and_scoped_pr_gate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            upstream = root / "upstream"
            upstream.mkdir()
            run_git(upstream, "init", "-q")
            run_git(upstream, "config", "user.name", "CI")
            run_git(upstream, "config", "user.email", "ci@example.com")
            (upstream / "app.py").write_text("def a(): return 1\n", encoding="utf-8")
            (upstream / "other.py").write_text("import importlib\ndef dyn(n): return importlib.import_module(n)\n", encoding="utf-8")
            run_git(upstream, "add", ".")
            commit_all(upstream, "c1")
            (upstream / "app.py").write_text("def a(x: int = 1): return x\n", encoding="utf-8")
            commit_all(upstream, "c2")

            # Shallow depth=1 clone via file:// protocol omits c1 ancestor
            shallow = root / "shallow"
            subprocess.run(
                ["git", "clone", "--depth", "1", upstream.as_uri(), str(shallow)],
                check=True,
                capture_output=True,
            )
            # Shallow missing HEAD~1 raises E_GIT cleanly (exit 3) without tracebacks
            rc_miss, _, err_miss = _run_cli(shallow, "check", "--base", "HEAD~1", "--head", "HEAD")
            self.assertEqual(rc_miss, cli.EXIT_INTERNAL)
            self.assertIn("E_GIT", err_miss)

            # Working-tree PR simulation on full repo:
            # Unbounded dynamic_import (`import_module(n)`) could dynamically import `app`,
            # so BOTH repo-wide `--strict` AND scoped `--scope change --require-complete` refuse COMPLETE (exit 4)!
            (upstream / "app.py").write_text("def a(x: int = 2, y: int = 0): return x + y\n", encoding="utf-8")
            rc_repo_strict, _, _ = _run_cli(upstream, "check", "--working-tree", "--strict", "--format", "json")
            self.assertEqual(rc_repo_strict, cli.EXIT_INCOMPLETE)
            rc_change_strict, out_ch, _ = _run_cli(
                upstream, "analyze", "--working-tree", "--scope", "change", "--require-complete", "--format", "json"
            )
            self.assertEqual(rc_change_strict, cli.EXIT_INCOMPLETE)
            self.assertEqual(json.loads(out_ch)["limitations"]["scope"]["change_status"], "PARTIAL")

            # Clean commit removing dynamic import so only a disjoint unresolved import remains
            (upstream / "disjoint").mkdir()
            (upstream / "disjoint" / "__init__.py").write_text("", encoding="utf-8")
            (upstream / "disjoint" / "extra.py").write_text("from missing_pkg import helper\ndef x(): return helper()\n", encoding="utf-8")
            (upstream / "other.py").write_text("def clean(): return 42\n", encoding="utf-8")
            run_git(upstream, "add", ".")
            commit_all(upstream, "replace dynamic with disjoint unresolved import")
            (upstream / "app.py").write_text("def a(x: int = 3, y: int = 1): return x + y\n", encoding="utf-8")
            rc_clean, out_clean, _ = _run_cli(
                upstream, "analyze", "--working-tree", "--scope", "change", "--require-complete", "--format", "json"
            )
            self.assertEqual(rc_clean, cli.EXIT_OK)
            self.assertEqual(json.loads(out_clean)["limitations"]["scope"]["change_status"], "COMPLETE")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
