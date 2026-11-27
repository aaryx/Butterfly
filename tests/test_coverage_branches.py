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

    def test_cli_json_human_output_errors_and_contracts_migrations(self) -> None:
        from butterfly.contracts import parse_config_keys, parse_migration, parse_openapi, track_migration_sequence
        from butterfly.errors import UsageError

        # 1. errors.to_dict full payload
        err_obj = UsageError("bad", detail="d", hint="h", context={"k": 1}).to_dict()
        self.assertEqual(err_obj, {"code": "E_USAGE", "message": "bad", "detail": "d", "hint": "h", "context": {"k": 1}})

        # 2. contracts migration sequence across all statement kinds + openapi + config edge cases
        m1 = parse_migration(
            "CREATE TABLE users (id INTEGER, email TEXT);\n"
            "ALTER TABLE users ADD COLUMN role TEXT NOT NULL;\n"
            "ALTER TABLE users RENAME COLUMN email TO contact_email;\n"
            "ALTER TABLE users DROP COLUMN role;\n"
            "ALTER TABLE users ALTER COLUMN contact_email SET NOT NULL;\n"
            "ALTER TABLE users RENAME TO accounts;\n"
            "DROP TABLE legacy_tbl;\n"
        )
        seq = track_migration_sequence([("migrations/001.sql", m1)])
        kinds = {t["kind"] for t in seq["breaking_transitions"]}
        self.assertTrue({"non_nullable_column_added", "column_dropped", "column_renamed", "table_renamed", "table_dropped"} <= kinds)
        self.assertEqual(parse_config_keys("{bad json", "config-json"), [])
        self.assertEqual(parse_config_keys("= bad toml", "config-toml"), [])
        self.assertEqual(parse_config_keys("a=1", "unknown-fmt"), [])
        self.assertEqual(parse_openapi("{bad json"), {})
        sw = parse_openapi(json.dumps({
            "swagger": "2.0",
            "paths": {
                "/u": {
                    "post": {
                        "parameters": [
                            {"in": "body", "schema": {"type": "object", "required": ["name"], "properties": {"name": {"type": "string"}}}},
                            {"in": "query", "name": "dry", "required": False, "type": "boolean"},
                        ],
                        "responses": {"200": {"description": "ok", "schema": {"type": "object", "properties": {"id": {"type": "integer"}}}}},
                    }
                }
            },
        }))
        self.assertIn("POST /u", sw)

        # 3. Full CLI format permutations (--output, --staged, compare/simulate, human outputs)
        (self.repo / "app.py").write_text("def target(a):\n    return a\n\ndef caller():\n    return target(1)\n", encoding="utf-8")
        (self.repo / ".butterfly").mkdir(exist_ok=True)
        (self.repo / ".butterfly" / "architecture.json").write_text(
            json.dumps({"schema_version": 1, "rules": [{"id": "NO-CYC", "type": "no_cycles"}]}),
            encoding="utf-8",
        )
        run_git(self.repo, "add", "app.py", ".butterfly")
        commit_all(self.repo, "base")
        (self.repo / "app.py").write_text("def target(a):\n    return a + 1\n\ndef caller():\n    return target(2)\n", encoding="utf-8")
        run_git(self.repo, "add", "app.py")
        commit_all(self.repo, "v2")

        # Stage an edit
        (self.repo / "app.py").write_text("def target(a, b=1):\n    return a + b\n\ndef caller():\n    return target(1)\n", encoding="utf-8")
        run_git(self.repo, "add", "app.py")

        patch_a = self.repo / "p_a.diff"
        patch_b = self.repo / "p_b.diff"
        patch_a.write_text("--- a/app.py\n+++ b/app.py\n@@ -1,2 +1,2 @@\n-def target(a):\n+def target(a, b=2):\n     return a + 1\n", encoding="utf-8")
        patch_b.write_text("--- a/app.py\n+++ b/app.py\n@@ -1,2 +1,2 @@\n-def target(a):\n+def target(a, c=3):\n     return a + 1\n", encoding="utf-8")
        out_file = self.repo / "out" / "report.json"

        def run_cli(*argv: str) -> tuple[int, str, str]:
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.main(["--path", str(self.repo), *argv])
            return code, out.getvalue(), err.getvalue()

        for args in (
            ("init", "--force"),
            ("doctor",),
            ("index", "--format", "json"),
            ("status",),
            ("analyze", "--staged", "--depth", "3", "--max-findings", "50", "--format", "json", "--output", str(out_file)),
            ("diff", "--staged", "--format", "json"),
            ("impact", "--file", "app.py", "--format", "json"),
            ("explain", "IMPACT-0001", "--format", "json"),
            ("slice", "IMPACT-0001", "--format", "json"),
            ("graph", "--format", "json"),
            ("coverage", "--format", "json"),
            ("tests", "--staged", "--format", "json"),
            ("simulate", "--base", "HEAD", "--patch", str(patch_a), "--compare-with", str(patch_b)),
            ("simulate", "--base", "HEAD", "--patch", str(patch_a), "--compare-with", str(patch_b), "--format", "json"),
            ("compare", "--base", "HEAD", "--left", str(patch_a), "--right", str(patch_b)),
            ("compare", "--base", "HEAD", "--left", str(patch_a), "--right", str(patch_b), "--format", "json"),
            ("policy", "check", "--staged", "--format", "json"),
            ("check", "--staged", "--format", "human"),
            ("check", "--staged", "--format", "json"),
            ("cache", "status", "--format", "json"),
            ("cache", "clear", "--format", "json"),
            ("architecture", "check"),
            ("history", "--symbol", "app.target"),
            ("evolution", "--from", "HEAD~1", "--to", "HEAD"),
        ):
            code, _out, err = run_cli(*args)
            self.assertEqual(code, 0, f"{args} failed: {err}")
        self.assertTrue(out_file.exists())

        # Usage / JSON error branches
        for bad_args, exp_code in (
            (["analyze", "--base", "HEAD"], 2),
            (["analyze", "--depth", "99"], 2),
            (["analyze", "--max-findings", "0"], 2),
            (["impact"], 2),
            (["impact", "--symbol", "does_not_exist_xyz", "--format", "json"], 4),
            (["simulate"], 2),
            (["simulate", "--remove", "app.target", "--base", "HEAD", "--format", "json"], 0),
            (["explain", "IMPACT-999999", "--format", "json"], 2),
            (["evidence", "inspect", "missing-id", "--format", "json"], 2),
            (["architecture", "explain", "ARCH-MISSING", "--format", "json"], 2),
        ):
            code, _out, _err = run_cli(*bad_args)
            self.assertEqual(code, exp_code, f"{bad_args} got {code} != {exp_code}")

    def test_pyextract_evidence_classify_contracts_impact_and_slice_branches(self) -> None:
        from butterfly.contracts import parse_workflows
        from butterfly.evidence import (
            COMPAT_MATCHED,
            COMPAT_PARTIAL,
            COMPAT_STALE,
            COMPAT_UNVERIFIED,
            EvidenceBundle,
            EvidenceError,
            EvidenceRecord,
            classify_bundle,
            parse_evidence_text,
        )
        from butterfly.impact import _failure_mode_for_finding
        from butterfly.model import Confidence, Edge, EdgeKind, Location, Resolution
        from butterfly.policy import validate_policy
        from butterfly.pyextract import extract_python
        from butterfly.resolve import build_graph
        from butterfly.semdiff import EntityChange
        from butterfly.tsadapter import TypeScriptAdapter

        # 1. pyextract rich Python syntax coverage (annotations, unpacking, global/nonlocal, walrus, class attrs)
        py_src = (
            "from typing import Optional, Union\n"
            "@cls_dec\n"
            "class Svc(Base):\n"
            "    class_dep: Helper\n"
            "    inst_alias = Worker()\n"
            "    def __init__(self, opt: Optional[Db], u: Union[Repo, None], p: Cache | None, n: None | Lock, amb: Union[A, B], bs: 'bad[', lst: list[int]):\n"
            "        self.db = Db()\n"
            "        if opt:\n"
            "            self.alt = Repo()\n"
            "    def run(self, items):\n"
            "        a, *b = items\n"
            "        ann: Helper = Helper()\n"
            "        c = 0\n"
            "        c += 1\n"
            "        for x in items:\n"
            "            pass\n"
            "        with ctx() as w:\n"
            "            pass\n"
            "        if (z := check()):\n"
            "            pass\n"
            "        try:\n"
            "            picked = A() if flag else B()\n"
            "            fixed = A() if True else B()\n"
            "            neg = B() if not False else A()\n"
            "        except RuntimeError as exc:\n"
            "            pass\n"
            "        global _G\n"
            "        _G = 1\n"
            "        def inner():\n"
            "            nonlocal c\n"
            "            return c\n"
            "        class LocalCls:\n"
            "            pass\n"
            "        fn = lambda v: v\n"
            "        import json as _j\n"
            "        return ann.go() + inner()\n"
        )
        pf = extract_python("mod.py", "mod", py_src, "h1")
        self.assertEqual(pf.status, "ok")
        self.assertIn("mod.Svc", pf.class_attributes)

        # 2. evidence parse + classify_bundle matrix (MATCHED by hash, PARTIAL, STALE, UNVERIFIED, OTel shapes)
        with tempfile.TemporaryDirectory() as td:
            for txt, fmt_try in [
                (json.dumps({"spans": [{"spanId": "1", "service": "api", "attributes": {"peer.service": "db", "code.filepath": "../bad"}}]}), "otel"),
                (json.dumps([{"spanId": "1", "service": "api", "attributes": {"code.function": "f"}}]), "otel"),
            ]:
                b = parse_evidence_text(txt, td, fmt=fmt_try)
                self.assertEqual(b.format, "otel")

            for bad_payload, fmt_try in [
                (json.dumps({"bad_otel": True}), "otel"),
                (json.dumps([]), "service-deps"),
                (json.dumps({"schema_version": 1, "snapshot": "bad", "records": []}), "native"),
                (json.dumps({"schema_version": 1, "snapshot": {"file_hashes": "bad"}, "records": []}), "native"),
                (json.dumps({"schema_version": 1, "records": "bad"}), "native"),
                (json.dumps({"schema_version": 1, "records": ["bad_rec"]}), "native"),
                (json.dumps({"files": "bad"}), "coverage-json"),
                (json.dumps({"dependencies": ["bad"]}), "service-deps"),
            ]:
                if bad_payload == "[]":
                    self.assertEqual(parse_evidence_text(bad_payload, td, fmt=fmt_try).records, [])
                else:
                    with self.assertRaises(EvidenceError):
                        parse_evidence_text(bad_payload, td, fmt=fmt_try)

            (Path(td) / "a.py").write_text("def f(): return 1\n", encoding="utf-8")
            snap = source.fs_snapshot(td, Config())
            real_hash = next(e.content_hash for e in snap.analysed() if e.rel_path == "a.py")

            b_hash_match = EvidenceBundle(
                evidence_id="e1", schema_version=1, format="native", source_kind="runtime_observed",
                label="h", source_path="h.json", file_hashes={"a.py": real_hash},
                records=[EvidenceRecord(kind="coverage", file="a.py", lines=[1])],
            )
            self.assertEqual(classify_bundle(b_hash_match, snapshot=snap)["compatibility"], COMPAT_MATCHED)

            b_hash_stale = EvidenceBundle(
                evidence_id="e2", schema_version=1, format="native", source_kind="runtime_observed",
                label="hs", source_path="hs.json", file_hashes={"a.py": "wronghash"},
                records=[EvidenceRecord(kind="coverage", file="a.py", lines=[1])],
            )
            self.assertEqual(classify_bundle(b_hash_stale, snapshot=snap)["compatibility"], COMPAT_STALE)

            b_partial = EvidenceBundle(
                evidence_id="e3", schema_version=1, format="native", source_kind="runtime_observed",
                label="p", source_path="p.json",
                records=[
                    EvidenceRecord(kind="coverage", file="a.py", lines=[1]),
                    EvidenceRecord(kind="coverage", file="missing.py", lines=[1]),
                ],
            )
            self.assertEqual(classify_bundle(b_partial, snapshot=snap)["compatibility"], COMPAT_PARTIAL)

            b_unmapped = EvidenceBundle(
                evidence_id="e4", schema_version=1, format="native", source_kind="runtime_observed",
                label="u", source_path="u.json",
                records=[EvidenceRecord(kind="coverage", file="missing.py", lines=[1])],
            )
            self.assertEqual(classify_bundle(b_unmapped, snapshot=snap)["compatibility"], COMPAT_UNVERIFIED)

            b_path_only = EvidenceBundle(
                evidence_id="e5", schema_version=1, format="native", source_kind="runtime_observed",
                label="po", source_path="po.json",
                records=[EvidenceRecord(kind="coverage", file="a.py", lines=[1])],
            )
            self.assertEqual(classify_bundle(b_path_only, snapshot=snap)["compatibility"], COMPAT_PARTIAL)

            b_svc_only = EvidenceBundle(
                evidence_id="e6", schema_version=1, format="service-deps", source_kind="runtime_observed",
                label="so", source_path="so.json",
                records=[EvidenceRecord(kind="service_dep", src="api", dst="db", service="api", target_service="db")],
            )
            self.assertEqual(classify_bundle(b_svc_only, snapshot=snap, known_services={"api"})["compatibility"], COMPAT_UNVERIFIED)
            b_svc_sha = EvidenceBundle(
                evidence_id="e7", schema_version=1, format="service-deps", source_kind="runtime_observed",
                label="ss", source_path="ss.json", git_sha="abc1234",
                records=[EvidenceRecord(kind="service_dep", src="api", dst="db", service="api", target_service="db")],
            )
            self.assertEqual(classify_bundle(b_svc_sha, snapshot=snap, head_sha="abc1234", known_services={"api"})["compatibility"], COMPAT_MATCHED)

        # 3. workflows + policy error paths + impact failure_mode matrix + default ctor TS
        for bad_wf in (
            "not-list",
            ["not-obj"],
            [{"id": ""}],
            [{"id": "w1"}, {"id": "w1"}],
            [{"id": "w1", "members": "bad"}],
            [{"id": "w1", "members": ["fn:a"], "criticality": "ultra"}],
        ):
            with self.assertRaises(ConfigError):
                parse_workflows(bad_wf)

        for bad_pol in (
            "not-obj",
            {"unknown_key": 1},
            {"unknown_handling": "never"},
            {"rules": "not-list"},
            {"rules": ["not-obj"]},
            {"rules": [{"id": "R1", "bad": 1}]},
            {"rules": [{"id": ""}]},
            {"rules": [{"id": "R1", "type": "no_cycles", "params": {}}]},
            {"rules": [{"id": "R1", "type": "incomplete_analysis", "verdict": "invalid"}]},
            {"rules": [{"id": "R1", "type": "incomplete_analysis", "params": "bad"}]},
        ):
            with self.assertRaises(ConfigError):
                validate_policy(bad_pol)

        dummy_edge = Edge("a", "b", EdgeKind.CALLS, "m", Resolution.RESOLVED, Confidence.STATIC, Location("a.py", 1))
        for cat, detail, sigs in [
            ("entity_removed", "", []),
            ("signature_changed", "", []),
            ("schema_object_removed", "", []),
            ("config_declaration_removed", "", []),
            ("contract_changed", "response_field_removed", []),
            ("contract_changed", "required_request_field_added", []),
            ("contract_changed", "authentication_requirement_changed", []),
            ("contract_changed", "other_contract_note", []),
            ("decorators_changed", "", []),
            ("bases_changed", "", []),
            ("body_changed", "", ["auth_check_changed"]),
            ("body_changed", "", ["boundary_condition_changed"]),
            ("body_changed", "", ["exception_behavior_changed"]),
            ("body_changed", "", ["return_contract_changed"]),
            ("body_changed", "", ["side_effect_changed"]),
        ]:
            mode, note = _failure_mode_for_finding(
                EntityChange("a", cat, "both", "function", "a.f", "a.py", 1, detail, behavioral_signals=sigs),
                [dummy_edge],
            )
            self.assertTrue(mode and note)

        # Overloaded TS method & default-constructor class via TS backend
        with tempfile.TemporaryDirectory() as td_ts:
            troot = Path(td_ts)
            (troot / "cls.ts").write_text(
                "export class Plain { ping(): number { return 1; } }\n"
                "export class Over {\n"
                "  fmt(x: number): string;\n"
                "  fmt(x: string): string;\n"
                "  fmt(x: number | string): string { return String(x); }\n"
                "}\n"
                "export function useIt(): string {\n"
                "  const p = new Plain();\n"
                "  const o = new Over();\n"
                "  return String(p.ping()) + o.fmt(1);\n"
                "}\n",
                encoding="utf-8",
            )
            ts_snap = source.fs_snapshot(str(troot), Config(languages=["typescript"]))
            ts_res = build_graph(ts_snap)
            targets = {ts_res.graph.nodes[e.dst].qualname for e in ts_res.graph.edges.values()}
            self.assertIn("cls.Plain", targets)
            self.assertIn("cls.Over.fmt", targets)

        # 4. Inheritance, super(), explicit super, inherited instance_attr, module_chain, follow_export, slice errors
        with tempfile.TemporaryDirectory() as td_res:
            rp = Path(td_res)
            (rp / "pkg").mkdir()
            (rp / "pkg" / "__init__.py").write_text("from pkg.core import Derived\n", encoding="utf-8")
            (rp / "pkg" / "helper.py").write_text("class Engine:\n    def start(self): return 1\n", encoding="utf-8")
            (rp / "pkg" / "core.py").write_text(
                "from pkg.helper import Engine\n"
                "class Base:\n"
                "    eng: Engine\n"
                "    def __init__(self):\n"
                "        self.eng = Engine()\n"
                "    def ping(self): return self.eng.start()\n"
                "class Derived(Base):\n"
                "    def run(self):\n"
                "        super().ping()\n"
                "        super(Derived, self).ping()\n"
                "        return self.eng.start()\n",
                encoding="utf-8",
            )
            (rp / "pkg" / "caller.py").write_text(
                "import pkg\n"
                "def use_pkg():\n"
                "    return pkg.Derived()\n",
                encoding="utf-8",
            )
            py_snap = source.fs_snapshot(str(rp), Config())
            py_res = build_graph(py_snap)
            py_edges = {(py_res.graph.nodes[e.src].qualname, py_res.graph.nodes[e.dst].qualname) for e in py_res.graph.edges.values()}
            self.assertIn(("pkg.core.Base.ping", "pkg.helper.Engine.start"), py_edges)
            self.assertIn(("pkg.core.Derived.run", "pkg.core.Base.ping"), py_edges)
            self.assertIn(("pkg.core.Derived.run", "pkg.helper.Engine.start"), py_edges)
            self.assertIn(("pkg.caller.use_pkg", "pkg.core.Derived"), py_edges)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
