"""Packaging and clean-environment installation verification."""

from __future__ import annotations

import importlib.util
import json
import os
import re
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

    def test_project_urls_point_at_the_real_repository(self):
        data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        urls = data["project"]["urls"]
        self.assertEqual(
            sorted(urls), ["Changelog", "Documentation", "Homepage", "Issues", "Repository"]
        )
        for label, url in urls.items():
            with self.subTest(url=label):
                self.assertRegex(url, r"^https://github\.com/aaryx/Butterfly")

    def test_declared_version_matches_the_package(self):
        data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        init_text = (ROOT / "butterfly" / "__init__.py").read_text(encoding="utf-8")
        match = re.search(r'^__version__ = "([^"]+)"$', init_text, re.MULTILINE)
        self.assertIsNotNone(match, "butterfly/__init__.py does not declare __version__")
        self.assertEqual(match.group(1), data["project"]["version"])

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
                self.assertTrue(any(n == "butterfly/_ts_extractor.cjs" for n in names))
                for forbidden in ("skills/", ".venv/", ".butterfly/", ".eval-corpus/", ".butterfly-backends/"):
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

            # Verify installed CLI outside checkout handles unavailable vs configured TS backend honestly
            no_ts_env = dict(os.environ)
            no_ts_env.pop("BUTTERFLY_TS_BACKEND", None)
            unavail = subprocess.run(
                [str(vbf), "backend", "doctor", "typescript", "--format", "json"],
                cwd=str(outside),
                env=no_ts_env,
                capture_output=True,
                text=True,
            )
            if not (Path.home() / ".butterfly" / "backends" / "ts" / "node_modules" / "typescript").exists():
                self.assertEqual(unavail.returncode, 3)
                self.assertFalse(json.loads(unavail.stdout)["adapters"]["typescript"]["availability"]["available"])

            ts_backend_dir = ROOT / ".butterfly-backends" / "ts"
            if ts_backend_dir.exists():
                ts_env = dict(no_ts_env, BUTTERFLY_TS_BACKEND=str(ts_backend_dir))
                ready = subprocess.run(
                    [str(vbf), "backend", "doctor", "typescript", "--format", "json"],
                    cwd=str(outside),
                    env=ts_env,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                self.assertTrue(json.loads(ready.stdout)["adapters"]["typescript"]["availability"]["available"])
                ts_repo = tmp / "ts_pkg_repo"
                ts_repo.mkdir()
                (ts_repo / ".butterfly").mkdir()
                (ts_repo / ".butterfly" / "config.json").write_text(
                    json.dumps({"schema_version": 1, "languages": ["typescript"]}), encoding="utf-8"
                )
                (ts_repo / "app.ts").write_text(
                    "export function greet(name: string) { return name; }\n"
                    "export function caller() { return greet('hi'); }\n",
                    encoding="utf-8",
                )
                run_git(ts_repo, "init", "-q")
                commit_all(ts_repo, "base")
                (ts_repo / "app.ts").write_text(
                    "export function greet(name: string, title: string) { return title + name; }\n"
                    "export function caller() { return greet('hi', 'Dr'); }\n",
                    encoding="utf-8",
                )
                commit_all(ts_repo, "sig change")
                ts_an = subprocess.run(
                    [str(vbf), "--path", str(ts_repo), "analyze", "--base", "HEAD~1", "--head", "HEAD", "--format", "json"],
                    cwd=str(outside),
                    env=ts_env,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                ts_doc = json.loads(ts_an.stdout)
                self.assertIn("app.caller", {f["affected"]["qualname"] for f in ts_doc["impact"]["findings"]})

    def test_upgrade_compatibility_from_legacy_config_and_old_adapter_cache(self):
        from butterfly import engine
        from butterfly.config import load_config
        from butterfly.store import FactCache

        with tempfile.TemporaryDirectory(prefix="butterfly-upgrade-") as td:
            repo = Path(td) / "legacy"
            repo.mkdir()
            run_git(repo, "init", "-q")
            run_git(repo, "config", "user.name", "Upgrader")
            run_git(repo, "config", "user.email", "up@example.com")
            (repo / ".butterfly").mkdir()
            # Minimal v1 config omitting newer fields (languages, max_files, traversal)
            (repo / ".butterfly" / "config.json").write_text('{"schema_version": 1, "roots": ["."]}', encoding="utf-8")
            (repo / "app.py").write_text("def a():\n    return 1\n", encoding="utf-8")
            run_git(repo, "add", ".")
            commit_all(repo, "legacy base")

            cfg = load_config(str(repo))
            self.assertEqual(list(cfg.languages), ["python"])
            # Seed a stale adapter_version='0.3.0' row into FactCache -> upgrade must invalidate & recompute safely
            import sqlite3
            cache = FactCache(str(repo), config_fingerprint=cfg.fingerprint())
            cache_db = cache.path
            cache.close()
            conn = sqlite3.connect(cache_db)
            try:
                conn.execute(
                    "INSERT OR REPLACE INTO file_facts (path, content_hash, adapter_version, facts) VALUES (?, ?, ?, ?)",
                    ("app.py", "dummy", "0.3.0", '{"invalid_old": true}'),
                )
                conn.commit()
            finally:
                conn.close()

            res = engine.analyze_repository(str(repo), mode="working-tree", use_cache=True)
            self.assertEqual(res.document["status"], "COMPLETE")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()

