"""Targeted unit and branch coverage tests for gitutil, config, services, tsadapter, source, store, and CLI."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from butterfly import cli, discovery, engine, gitutil, source
from butterfly.config import Config, TraversalPolicy, load_config, write_default_config
from butterfly.errors import ConfigError, GitError
from butterfly.services import (
    discover_services,
    match_target_service_from_url,
    parse_services_manifest,
    scoped_endpoint_qualname,
)
from butterfly.store import FactCache, cache_status, clear as clear_cache
from butterfly.tsadapter import (
    JavaScriptAdapter,
    TypeScriptAdapter,
    _parse_tsconfig_from_snapshot,
    _strip_jsonc,
    extract_ts_js_batch,
    probe_ts_backend,
)
from tests.support import TempRepoCase, commit_all, run_git


class GitUtilErrorAndPlumbingTests(TempRepoCase):
    def test_validate_ref_and_error_branches(self):
        with self.assertRaises(GitError):
            gitutil.validate_ref("-flag")
        with self.assertRaises(GitError):
            gitutil.validate_ref("bad ref with spaces")
        with self.assertRaises(GitError):
            gitutil.rev_parse(str(self.repo), "nonexistent_branch_xyz")

        with mock.patch("subprocess.run", side_effect=FileNotFoundError("no git")):
            with self.assertRaises(GitError):
                gitutil.run_git(str(self.repo), ["status"])
            self.assertFalse(gitutil.is_repository(str(self.repo)))

        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired(["git"], 1)):
            with self.assertRaises(GitError):
                gitutil.run_git(str(self.repo), ["status"], timeout=1)

    def test_unborn_unrelated_cat_file_and_status(self):
        with tempfile.TemporaryDirectory() as td:
            empty_repo = Path(td) / "unborn"
            empty_repo.mkdir()
            run_git(empty_repo, "init", "-q")
            self.assertTrue(gitutil.is_repository(str(empty_repo)))
            self.assertIsNotNone(gitutil.git_dir(str(empty_repo)))
            self.assertIsNone(gitutil.head_commit(str(empty_repo)))
            self.assertEqual(gitutil.cat_file_batch(str(empty_repo), []), {})
            self.assertEqual(gitutil.cat_file_batch(str(empty_repo), ["HEAD:missing.py"]), {"HEAD:missing.py": None})
            self.assertFalse(gitutil.is_shallow(str(empty_repo)))
            self.assertFalse(gitutil.has_unmerged(str(empty_repo)))
            self.assertIsNone(gitutil.git_dir(str(Path(td))))

        # Two commits + staged edit + status + ls_tree + merge_base None on orphan branch
        (self.repo / "mod.py").write_text("x = 1\n", encoding="utf-8")
        run_git(self.repo, "add", "mod.py")
        commit_all(self.repo, "first")
        c1 = gitutil.rev_parse(str(self.repo), "HEAD")
        (self.repo / "mod.py").write_text("x = 2\n", encoding="utf-8")
        run_git(self.repo, "add", "mod.py")
        self.assertTrue(gitutil.diff_name_status(str(self.repo), cached=True))
        self.assertTrue(gitutil.working_tree_status(str(self.repo)))
        self.assertTrue(any(p == "mod.py" for p, _ in gitutil.ls_tree(str(self.repo), c1)))

        run_git(self.repo, "checkout", "--orphan", "orphan_branch")
        (self.repo / "orphan.py").write_text("y = 1\n", encoding="utf-8")
        run_git(self.repo, "add", "orphan.py")
        commit_all(self.repo, "orphan")
        c2 = gitutil.rev_parse(str(self.repo), "HEAD")
        self.assertIsNone(gitutil.merge_base(str(self.repo), c1, c2))
        self.assertTrue(gitutil.diff_name_status(str(self.repo), base=c1, head=c2))

    def test_cat_file_malformed_headers_handled_safely(self):
        fake = gitutil.GitResult(["cat-file"], 0, b"badheader\nno_int x y\n", "")
        with mock.patch("butterfly.gitutil.run_git", return_value=fake):
            res = gitutil.cat_file_batch(str(self.repo), ["a", "b", "c"])
        self.assertEqual(res, {"a": None, "b": None, "c": None})


class ConfigServicesAndTsAdapterEdgeTests(unittest.TestCase):
    def test_config_validation_and_workflows_errors(self):
        for bad in (
            "not-a-dict",
            {"bad_key": 1},
            {"roots": []},
            {"roots": ""},
            {"exclude": "not-list"},
            {"languages": "python"},
            {"languages": ["ruby"]},
            {"traversal": "bad"},
            {"traversal": {"unknown_t": 5}},
        ):
            with self.assertRaises(ConfigError):
                Config.from_dict(bad)  # type: ignore[arg-type]

        cfg = Config.from_dict({"roots": ["src"], "traversal": {"max_depth": 4}})
        self.assertEqual(cfg.to_dict()["roots"], ["src"])
        self.assertEqual(TraversalPolicy.from_dict({"max_nodes": 50}).max_nodes, 50)

        with tempfile.TemporaryDirectory() as td:
            p1 = write_default_config(td, overwrite=False)
            self.assertTrue(p1.endswith("config.json"))
            p2 = write_default_config(td, overwrite=False)
            self.assertEqual(p1, p2)
            (Path(td) / ".butterfly" / "workflows.json").write_text("{corrupt", encoding="utf-8")
            with self.assertRaises(ConfigError):
                engine.load_workflows(td)

    def test_services_manifest_discovery_and_url_matching(self):
        for bad in (
            "not-a-dict",
            {"services": "nope"},
            {"services": ["bad-entry"]},
            {"services": [{"roots": ["a"]}]},
            {"services": [{"name": ""}, {"name": "a"}]},
            {"services": [{"name": "a", "roots": ["a"]}, {"name": "a", "roots": ["b"]}]},
        ):
            with self.assertRaises(ConfigError):
                parse_services_manifest(bad)  # type: ignore[arg-type]

        specs = parse_services_manifest(
            {
                "services": [
                    {
                        "name": "orders",
                        "roots": ["services/orders"],
                        "base_urls": ["https://api.example.com/orders", "/api/orders"],
                        "api_version": "v2",
                    }
                ]
            }
        )
        self.assertEqual(scoped_endpoint_qualname("get", "/items", service="orders", api_version="v2"), "orders@v2::GET /items")
        self.assertEqual(match_target_service_from_url("https://api.example.com/orders/123", specs), ("orders", "/123"))
        self.assertEqual(match_target_service_from_url("/api/orders/123", specs), ("orders", "/123"))

        snap_bad = SimpleNamespace(files={".butterfly/services.json": b"{bad"}, analysed=lambda: [])
        with self.assertRaises(ConfigError):
            discover_services(snap_bad)

        snap_dirs = SimpleNamespace(
            files={},
            analysed=lambda: [
                SimpleNamespace(rel_path="services/billing/app.py"),
                SimpleNamespace(rel_path="apps/web/index.ts"),
            ],
        )
        discovered = discover_services(snap_dirs)
        self.assertEqual([s.name for s in discovered], ["billing", "web"])

    def test_tsadapter_jsonc_extract_file_and_subprocess_failures(self):
        stripped = _strip_jsonc('{\n // comment\n "url": "http://a//b", /* block */ "arr": [1,],\n}')
        self.assertEqual(json.loads(stripped)["url"], "http://a//b")
        snap = SimpleNamespace(
            files={
                "tsconfig.json": json.dumps(
                    {
                        "compilerOptions": {
                            "baseUrl": "./src",
                            "paths": {"@/*": ["src/*"], "../bad/*": ["../escape/*"]},
                        }
                    }
                ).encode("utf-8")
            }
        )
        tsconf = _parse_tsconfig_from_snapshot(snap)
        self.assertEqual(tsconf["baseUrl"], "./src")
        self.assertIn("@/*", tsconf["paths"])

        snap_bad = SimpleNamespace(files={"tsconfig.json": b"{bad"})
        self.assertEqual(_parse_tsconfig_from_snapshot(snap_bad), {})

        # Real single-file extract_file on TypeScript & JavaScript adapters
        ir_ts = TypeScriptAdapter().extract_file("a.ts", "a", "export function f(x: number) { return x; }", "h1")
        ir_js = JavaScriptAdapter().extract_file("b.js", "b", "export function g(y) { return y; }", "h2")
        self.assertEqual(ir_ts.status, "ok")
        self.assertEqual(ir_js.status, "ok")

        # Subprocess timeout, bad exit, malformed JSON, and oversized output guards
        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired(["node"], 1)):
            out = extract_ts_js_batch([("a.ts", "a", "typescript", "export const x = 1;", "h", False)])
            self.assertEqual(out[0].status, "parse_error")
        with mock.patch("subprocess.run", return_value=SimpleNamespace(returncode=2, stdout=b"", stderr=b"boom")):
            out = extract_ts_js_batch([("a.ts", "a", "typescript", "export const x = 1;", "h", False)])
            self.assertEqual(out[0].status, "parse_error")
        with mock.patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout=b"{badjson", stderr=b"")):
            out = extract_ts_js_batch([("a.ts", "a", "typescript", "export const x = 1;", "h", False)])
            self.assertEqual(out[0].status, "parse_error")
        with mock.patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout=b"x" * 100, stderr=b"")):
            out = extract_ts_js_batch(
                [("a.ts", "a", "typescript", "export const x = 1;", "h", False)],
                max_output_bytes=10,
            )
            self.assertEqual(out[0].status, "parse_error")


class SourceStoreDiscoveryAndInProcessCliTests(TempRepoCase):
    def test_index_snapshot_and_store_corruption_recovery(self):
        (self.repo / ".gitignore").write_text("*.ignored.py\n", encoding="utf-8")
        (self.repo / "kept.py").write_text("def ok(): return 1\n", encoding="utf-8")
        (self.repo / "skip.ignored.py").write_text("def no(): return 0\n", encoding="utf-8")
        (self.repo / "notes.binext").write_bytes(b"\x00\x01")
        run_git(self.repo, "add", ".gitignore", "kept.py", "notes.binext")
        run_git(self.repo, "add", "-f", "skip.ignored.py")
        commit_all(self.repo, "commit mix")

        idx_snap = source.index_snapshot(str(self.repo), Config())
        self.assertIn("kept.py", idx_snap.files)
        self.assertNotIn("skip.ignored.py", idx_snap.files)
        self.assertEqual(idx_snap.text("missing.py"), "")

        # Corrupt cache file triggers quarantine and W_CACHE_RECOVERED diagnostic
        cache = FactCache(str(self.repo), config_fingerprint="fp1")
        cache.close()
        Path(cache.path).write_bytes(b"corrupt sqlite bytes")
        rebuilt = FactCache(str(self.repo), config_fingerprint="fp1")
        try:
            self.assertTrue(any(d.get("code") == "W_CACHE_RECOVERED" for d in rebuilt.diagnostics))
            self.assertTrue(cache_status(str(self.repo), config_fingerprint="fp1")["exists"])
        finally:
            rebuilt.close()
        self.assertTrue(clear_cache(str(self.repo)))

    def test_in_process_cli_main_covers_commands_and_error_exits(self):
        (self.repo / "app.py").write_text("def target(a):\n    return a\n\ndef caller():\n    return target(1)\n", encoding="utf-8")
        run_git(self.repo, "add", "app.py")
        commit_all(self.repo, "base")
        (self.repo / "app.py").write_text("def target(a, b=1):\n    return a + b\n\ndef caller():\n    return target(1)\n", encoding="utf-8")
        commit_all(self.repo, "change")

        def run_cli(*argv: str) -> tuple[int, str, str]:
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.main(["--path", str(self.repo), *argv])
            return code, out.getvalue(), err.getvalue()

        for args in (
            ("version",),
            ("init",),
            ("doctor", "--format", "json"),
            ("backend", "doctor", "python", "--format", "json"),
            ("backend", "status"),
            ("index",),
            ("status", "--format", "json"),
            ("analyze", "--base", "HEAD~1", "--head", "HEAD", "--format", "json"),
            ("diff", "--base", "HEAD~1", "--head", "HEAD"),
            ("impact", "--symbol", "app.target"),
            ("impact", "--file", "app.py"),
            ("explain", "IMPACT-0001"),
            ("slice", "IMPACT-0001", "--include-source"),
            ("graph", "--format", "dot"),
            ("coverage",),
            ("tests", "--base", "HEAD~1", "--head", "HEAD"),
            ("simulate", "--remove", "app.target"),
            ("policy", "check", "--base", "HEAD~1", "--head", "HEAD"),
            ("check", "--base", "HEAD~1", "--head", "HEAD", "--format", "markdown"),
            ("report", "--format", "sarif"),
            ("cache", "status"),
            ("cache", "clear"),
        ):
            code, _out, err = run_cli(*args)
            self.assertEqual(code, 0, f"{args} failed: {err}")

        code_bad, _, _ = run_cli("explain", "IMPACT-999999")
        self.assertEqual(code_bad, 2)
        code_unknown_backend, _, _ = run_cli("backend", "doctor", "cobol")
        self.assertEqual(code_unknown_backend, 2)
        with mock.patch.dict(cli.COMMANDS, {"version": mock.Mock(side_effect=KeyboardInterrupt())}):
            code_kb, _, _ = run_cli("version")
            self.assertEqual(code_kb, 130)
        with mock.patch.dict(cli.COMMANDS, {"version": mock.Mock(side_effect=OSError("disk error"))}):
            code_os, _, _ = run_cli("version")
            self.assertEqual(code_os, 3)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
