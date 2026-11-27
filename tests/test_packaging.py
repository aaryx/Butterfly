"""Packaging and clean-environment installation verification."""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

from tests.support import ROOT, apply_overlay, commit_all, run_git


class PackagingMetadataTests(unittest.TestCase):
    def test_pyproject_declares_zero_runtime_deps_and_valid_entrypoint(self):
        data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        proj = data["project"]
        self.assertEqual(proj["name"], "butterfly-change-intelligence")
        self.assertEqual(proj["dependencies"], [])
        self.assertEqual(proj["scripts"]["butterfly"], "butterfly.cli:main")
        self.assertIn(">=3.11", proj["requires-python"])
        self.assertEqual(data["tool"]["setuptools"]["packages"], ["butterfly"])
        self.assertFalse(data["tool"]["setuptools"]["include-package-data"])

    def test_wheel_build_and_isolated_outside_checkout_execution(self):
        if importlib.util.find_spec("build") is None or importlib.util.find_spec("setuptools") is None:
            self.skipTest("PEP 517 build/setuptools backend not installed in active interpreter")
        with tempfile.TemporaryDirectory(prefix="butterfly-pkg-test-") as td:
            tmp = Path(td)
            dist_dir = tmp / "dist"
            subprocess.run(
                [sys.executable, "-m", "build", "--no-isolation", "--outdir", str(dist_dir)],
                cwd=str(ROOT),
                check=True,
                capture_output=True,
                text=True,
            )
            whls = list(dist_dir.glob("*.whl"))
            tarballs = list(dist_dir.glob("*.tar.gz"))
            self.assertEqual(len(whls), 1)
            self.assertEqual(len(tarballs), 1)

            import zipfile
            with zipfile.ZipFile(whls[0]) as zf:
                names = zf.namelist()
                self.assertTrue(any(n == "butterfly/__init__.py" for n in names))
                for forbidden in ("skills/", ".venv/", ".butterfly/", ".eval-corpus/"):
                    self.assertFalse(any(forbidden in n for n in names), f"leaked {forbidden}")

            # Install built wheel into clean venv and test from an external cwd
            venv_dir = tmp / "clean_venv"
            subprocess.run([sys.executable, "-m", "venv", str(venv_dir)], check=True)
            bin_dir = venv_dir / ("Scripts" if sys.platform.startswith("win") else "bin")
            vpy = bin_dir / ("python.exe" if sys.platform.startswith("win") else "python")
            vbf = bin_dir / ("butterfly.exe" if sys.platform.startswith("win") else "butterfly")

            subprocess.run(
                [str(vpy), "-m", "pip", "install", "--no-index", "--no-deps", str(whls[0])],
                check=True,
                capture_output=True,
            )
            outside = tmp / "outside"
            outside.mkdir()
            for cmd in (["--version"], ["--help"], ["doctor"]):
                res = subprocess.run([str(vbf), *cmd], cwd=str(outside), capture_output=True, text=True, check=True)
                self.assertEqual(res.returncode, 0)

            repo = tmp / "target_repo"
            shutil.copytree(ROOT / "fixtures" / "butterfly-commerce-lab", repo, ignore=shutil.ignore_patterns(".butterfly"))
            run_git(repo, "init", "-q")
            commit_all(repo, "base")
            apply_overlay(repo, "signature-change")
            commit_all(repo, "signature change")

            idx_res = subprocess.run([str(vbf), "--path", str(repo), "index"], cwd=str(outside), capture_output=True, text=True, check=True)
            self.assertEqual(idx_res.returncode, 0)
            an_res = subprocess.run(
                [str(vbf), "--path", str(repo), "analyze", "--base", "HEAD~1", "--head", "HEAD", "--format", "json"],
                cwd=str(outside),
                capture_output=True,
                text=True,
                check=True,
            )
            doc = json.loads(an_res.stdout)
            self.assertEqual(doc["tool"]["name"], "butterfly")
            self.assertTrue(doc["impact"]["findings"])

            # Uninstall -> confirm removed -> reinstall
            subprocess.run(
                [str(vpy), "-m", "pip", "uninstall", "-y", "butterfly-change-intelligence"],
                check=True,
                capture_output=True,
            )
            self.assertFalse(vbf.exists())
            subprocess.run(
                [str(vpy), "-m", "pip", "install", "--no-index", "--no-deps", str(whls[0])],
                check=True,
                capture_output=True,
            )
            self.assertTrue(vbf.exists())
            re_ver = subprocess.run([str(vbf), "--version"], cwd=str(outside), capture_output=True, text=True, check=True)
            self.assertIn("butterfly", re_ver.stdout)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()

