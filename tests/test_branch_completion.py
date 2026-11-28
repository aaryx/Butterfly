"""Comprehensive branch completion tests across engine, contracts, resolve, fusion, and simulate."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from butterfly import engine, gitutil
from butterfly.config import Config
from butterfly.contracts import diff_openapi, parse_openapi, parse_sql
from butterfly.errors import ConfigError, GitError
from butterfly.fusion import _find_node, _node_matches_name, fuse_evidence
from butterfly.model import Confidence, Edge, EdgeKind, Graph, Location, Node, NodeKind, Resolution
from butterfly.report import render
from butterfly.resolve import build_graph
from butterfly.semdiff import ChangeSet, EntityChange
from butterfly.simulate import apply_patches, parse_patch
from butterfly.source import fs_snapshot
from tests.support import TempRepoCase, commit_all, run_git


class EngineSnapshotAndContractBranchTests(TempRepoCase):
    def test_select_snapshots_staged_unborn_direct_shallow_and_bad_openapi(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            non_git = Path(td) / "nongit"
            non_git.mkdir()
            with self.assertRaises(GitError):
                engine.select_snapshots(str(non_git), Config(), mode="working-tree", base=None, head=None, direct=False)
            with self.assertRaises(ConfigError):
                engine.select_snapshots(str(self.repo), Config(), mode="bogus_mode", base=None, head=None, direct=False)

            unborn = Path(td) / "unborn"
            unborn.mkdir()
            run_git(unborn, "init", "-q")
            (unborn / "m.py").write_text("x = 1\n", encoding="utf-8")
            run_git(unborn, "add", "m.py")
            old_s, new_s, cmp_s = engine.select_snapshots(
                str(unborn), Config(), mode="staged", base=None, head=None, direct=False
            )
            self.assertEqual(old_s.label, "unborn-head")
            self.assertIn("m.py", new_s.files)
            self.assertTrue(any("unborn" in n.lower() for n in cmp_s.notes))

        # Staged unmerged flag + direct comparison + shallow merge-base None + corrupt openapi notes
        (self.repo / "app.py").write_text("def f(): return 1\n", encoding="utf-8")
        (self.repo / "openapi.json").write_text('{"openapi":"3.0.3","paths":{"/x":{"get":{"responses":{"200":{"description":"ok"}}}}}}', encoding="utf-8")
        run_git(self.repo, "add", ".")
        commit_all(self.repo, "c1")
        (self.repo / "app.py").write_text("def f(a=1): return a\n", encoding="utf-8")
        (self.repo / "openapi.json").write_text("{corrupt openapi", encoding="utf-8")
        commit_all(self.repo, "c2")

        res_dir = engine.analyze_repository(str(self.repo), mode="base-head", base="HEAD~1", head="HEAD", direct=True)
        self.assertTrue(any("could not be parsed" in n for n in res_dir.document["change_set"]["notes"]))

        with mock.patch("butterfly.gitutil.has_unmerged", return_value=True):
            _o, _n, cmp_u = engine.select_snapshots(str(self.repo), Config(), mode="staged", base=None, head=None, direct=False)
            self.assertTrue(any("unmerged" in n for n in cmp_u.notes))
        with mock.patch("butterfly.gitutil.merge_base", return_value=None), mock.patch("butterfly.gitutil.is_shallow", return_value=True):
            _o, _n, cmp_sh = engine.select_snapshots(str(self.repo), Config(), mode="base-head", base="HEAD~1", head="HEAD", direct=False)
            self.assertTrue(any("shallow clone" in n for n in cmp_sh.notes))
        with self.assertRaises(ConfigError):
            engine.select_snapshots(str(self.repo), Config(), mode="base-head", base="HEAD", head=None, direct=False)


class ContractsSqlAndOpenApiBranchTests(unittest.TestCase):
    def test_sql_and_openapi_diff_edge_cases(self) -> None:
        self.assertIsNone(parse_sql("   ;  "))
        self.assertIsNone(parse_sql("SELECT 1"))
        ddl = parse_sql(
            "CREATE TABLE items (id INTEGER NOT NULL, price NUMERIC, CHECK (price > 0), PRIMARY KEY (id), , FOREIGN KEY (id) REFERENCES users(id));"
        )
        self.assertEqual(ddl.kind, "create_table")
        self.assertIn("items.id", ddl.columns)
        ins = parse_sql("INSERT INTO items VALUES (1, 2);")
        self.assertEqual(ins.columns, [])
        upd = parse_sql("UPDATE items SET items.price = 10 WHERE items.id = 1;", {"items": {"id", "price"}})
        self.assertIn("items.price", upd.columns)

        # OpenAPI edge cases & diffing enum/nullable/parameter/response/security changes
        self.assertEqual(parse_openapi(json.dumps(["not_dict"])), {})
        self.assertEqual(parse_openapi(json.dumps({"paths": "not_dict"})), {})
        old_api = parse_openapi(json.dumps({
            "paths": {
                "/broken": "not_dict",
                "/badmethod": {"trace": {}},
                "/v1/items": {
                    "post": {
                        "security": [{"bearer": []}],
                        "parameters": [
                            "not_dict",
                            {"in": "query", "name": "mode", "required": False, "schema": {"type": "string"}},
                        ],
                        "requestBody": {
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "status": {"type": "string", "enum": ["open", "closed"], "nullable": False},
                                            "tag": {"type": "string"},
                                        },
                                        "required": ["status"],
                                    }
                                }
                            }
                        },
                        "responses": {
                            "200": {"content": {"application/json": {"schema": {"type": "object", "properties": {"id": {"type": "string"}, "extra": {"type": "string"}}}}}},
                            "201": {"description": "created"},
                        },
                    }
                },
            }
        }))
        new_api = parse_openapi(json.dumps({
            "paths": {
                "/v1/items": {
                    "post": {
                        "parameters": [
                            {"in": "query", "name": "mode", "required": True, "schema": {"type": "integer"}},
                        ],
                        "requestBody": {
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "status": {"type": "string", "enum": ["open"], "nullable": True},
                                            "tag": {"type": "string"},
                                            "must_have": {"type": "string"},
                                        },
                                        "required": ["status", "must_have"],
                                    }
                                }
                            }
                        },
                        "responses": {
                            "200": {"content": {"application/json": {"schema": {"type": "object", "properties": {"id": {"type": "integer"}}}}}},
                        },
                    }
                },
            }
        }))
        changes = diff_openapi(old_api, new_api)
        self.assertTrue(any(c.breaking for c in changes))


class ResolutionAndFusionEdgeBranchTests(unittest.TestCase):
    def test_imports_super_ambiguous_inheritance_and_fusion_node_matching(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rp = Path(td)
            (rp / "pkg").mkdir()
            (rp / "pkg" / "__init__.py").write_text("", encoding="utf-8")
            (rp / "pkg" / "bases.py").write_text(
                "class H1:\n    def go(self): return 1\n"
                "class H2:\n    def go(self): return 2\n"
                "class MixA:\n    def act(self): return 1\n"
                "class MixB:\n    def act(self): return 2\n"
                "class AmbAttr:\n    def __init__(self, flag):\n        self.h = H1() if flag else H2()\n    def call_amb(self):\n        return self.h.go()\n"
                "class AmbSuper(MixA, MixB):\n    def call_sup(self):\n        super().act()\n        super().missing_m()\n        super(MixA, self).act()\n        super()\n",
                encoding="utf-8",
            )
            (rp / "pkg" / "broken_imports.py").write_text(
                "import pkg.nonexistent\n"
                "from pkg.bases import MissingSym\n"
                "from ....too_deep import x\n"
                "def run():\n"
                "    return pkg.nonexistent() + MissingSym()\n",
                encoding="utf-8",
            )
            snap = fs_snapshot(str(rp), Config())
            res = build_graph(snap)
            cats = {u["category"] for u in res.unresolved}
            self.assertIn("unresolved_import", cats)
            self.assertIn("unresolved_import_symbol", cats)
            self.assertIn("ambiguous_method", cats)

        # Fusion helper edge branches (_find_node ambiguity/empty, _node_matches_name, report render variants)
        g = Graph("s1")
        g.add_node(Node("fn:a.dup", NodeKind.FUNCTION, "dup", "a.dup", Location("a.py", 1)))
        g.add_node(Node("fn:b.dup", NodeKind.FUNCTION, "dup", "b.dup", Location("b.py", 1)))
        g.add_node(Node("ep:s::GET /x", NodeKind.ENDPOINT, "GET /x", "s::GET /x", Location("a.py", 2), meta={"service": "s"}))
        g.finalize()
        self.assertIsNone(_find_node(g, ""))
        self.assertIsNone(_find_node(g, "dup"))
        self.assertFalse(_node_matches_name(None, "x"))
        self.assertTrue(_node_matches_name(g.nodes["ep:s::GET /x"], "GET /x"))

        # Patch apply edge errors & helpers
        from butterfly.errors import PatchError
        from butterfly.simulate import Hunk, _apply_hunks, _clean_path

        self.assertEqual(_clean_path("/dev/null"), "/dev/null")
        self.assertEqual(_clean_path("plain/path.py\t2026-01-01"), "plain/path.py")
        with self.assertRaises(PatchError):
            parse_patch("")
        with self.assertRaises(PatchError):
            parse_patch("--- a/x.py\nnot a plus header\n")
        with self.assertRaises(PatchError):
            parse_patch("@@ -1,1 +1,1 @@\n-a\n+b\n")
        with self.assertRaises(PatchError):
            parse_patch("--- a/x.py\n+++ b/x.py\n@@ bad header @@\n")
        parsed_nl = parse_patch("--- a/x.py\n+++ b/x.py\n@@ -1,1 +1,1 @@\n-old\n+new\n\\ No newline at end of file\n")
        self.assertEqual(len(parsed_nl), 1)

        with self.assertRaises(PatchError):
            apply_patches({"a.py": "line1\n"}, parse_patch("--- a/a.py\n+++ b/a.py\n@@ -1,1 +1,1 @@\n-wrong\n+right\n"))
        with self.assertRaises(PatchError):
            apply_patches({"a.py": "line1\n"}, parse_patch("--- a/missing.py\n+++ b/missing.py\n@@ -1,1 +1,1 @@\n-a\n+b\n"))
        with self.assertRaises(PatchError):
            apply_patches({"a.py": "line1\n"}, parse_patch("--- a/a.py\n+++ b/a.py\n@@ -5,1 +5,1 @@\n line1\n"))
        with self.assertRaises(PatchError):
            apply_patches({"a.py": "line1\n"}, parse_patch("--- a/a.py\n+++ b/a.py\n@@ -1,1 +1,1 @@\n line1\n wrong_eof_ctx\n"))
        with self.assertRaises(PatchError):
            _apply_hunks(
                "l1\nl2\n",
                [Hunk(1, 2, 1, 2, [" l1", " l2"]), Hunk(1, 1, 1, 1, ["-l1", "+x"])],
                "a.py",
            )
        with self.assertRaises(PatchError):
            _apply_hunks("l1\n", [Hunk(1, 1, 1, 1, ["?bad"])], "a.py")

        # Create + delete + no-trailing-newline patch simulation
        ov, ov_notes = apply_patches(
            {"gone.py": "x\n", "noeol.py": "one\ntwo"},
            parse_patch(
                "--- /dev/null\n+++ b/created.py\n@@ -0,0 +1,1 @@\n+z = 1\n"
                "--- a/gone.py\n+++ /dev/null\n"
                "--- a/noeol.py\n+++ b/noeol.py\n@@ -1,2 +1,2 @@\n one\n-two\n+TWO\n"
            ),
        )
        self.assertEqual(ov["created.py"], "z = 1")
        self.assertIsNone(ov["gone.py"])
        self.assertEqual(ov["noeol.py"], "one\nTWO")
        self.assertEqual(len(ov_notes), 3)


class TsAdapterAndSourceSnapshotBranchTests(TempRepoCase):
    def test_ts_adapter_helpers_batch_split_and_source_snapshots(self) -> None:
        import os
        from butterfly import tsadapter
        from butterfly.source import git_snapshot, index_snapshot, overlay_snapshot

        self.assertEqual(tsadapter.ts_module_name_for("README.txt"), ("README.txt", False))
        cleaned = tsadapter._strip_jsonc('{"k":"v\\"q" /* c */,// d\n"n":1,}')
        self.assertEqual(json.loads(cleaned), {"k": 'v"q', "n": 1})

        class _FakeSnap:
            def __init__(self, payload: str | None) -> None:
                self.files = {"tsconfig.json": payload.encode("utf-8")} if payload is not None else {}

        self.assertEqual(tsadapter._parse_tsconfig_from_snapshot(_FakeSnap("{bad")), {})
        self.assertEqual(tsadapter._parse_tsconfig_from_snapshot(_FakeSnap('{"compilerOptions": "no"}')), {})
        self.assertEqual(
            tsadapter._parse_tsconfig_from_snapshot(
                _FakeSnap('{"compilerOptions": {"paths": {"bad": "str", "up": ["../x"]}}}')
            ),
            {},
        )
        self.assertEqual(tsadapter.extract_ts_js_batch([]), [])

        with tempfile.TemporaryDirectory() as td:
            fake_pkg_dir = Path(td) / "badts"
            (fake_pkg_dir / "node_modules" / "typescript").mkdir(parents=True)
            (fake_pkg_dir / "node_modules" / "typescript" / "package.json").write_text(
                '{"version": "7.0.0"}', encoding="utf-8"
            )
            (fake_pkg_dir / "package.json").write_text("{corrupt", encoding="utf-8")
            with mock.patch.dict(os.environ, {"BUTTERFLY_TS_BACKEND": str(fake_pkg_dir)}):
                _ = tsadapter._find_typescript_package()

        with mock.patch("butterfly.tsadapter._find_typescript_package", return_value=None):
            av_no_ts = tsadapter.probe_ts_backend("typescript")
            self.assertFalse(av_no_ts.available)
            self.assertIn("typescript", av_no_ts.missing_dependencies)
        with mock.patch("butterfly.tsadapter._worker_path", return_value=Path(self.repo) / "missing_worker.cjs"):
            av_no_w = tsadapter.probe_ts_backend("typescript")
            self.assertFalse(av_no_w.available)

        # Batch splitting on max_batch_targets AND returncode == 2 half-split retry
        two_targets = [
            ("src/a.ts", "src.a", "typescript", "export function fa() { return 1; }\n", "ha", False),
            ("src/b.ts", "src.b", "typescript", "export function fb() { return 2; }\n", "hb", False),
        ]
        orig_limit = tsadapter.DEFAULT_BUDGETS["max_batch_targets"]
        try:
            tsadapter.DEFAULT_BUDGETS["max_batch_targets"] = 1
            split_irs = tsadapter.extract_ts_js_batch(two_targets)
            self.assertEqual(len(split_irs), 2)
        finally:
            tsadapter.DEFAULT_BUDGETS["max_batch_targets"] = orig_limit

        mock_fail = mock.MagicMock(returncode=2, stdout="", stderr="too big")
        with mock.patch("subprocess.run", return_value=mock_fail):
            err_irs = tsadapter.extract_ts_js_batch(two_targets)
            self.assertEqual([r.status for r in err_irs], ["parse_error", "parse_error"])

        # Source snapshots: gitignore rules, excluded dirs, unsupported files, overlay deletes
        (self.repo / ".gitignore").write_text("ignored.py\n", encoding="utf-8")
        (self.repo / "ignored.py").write_text("x = 1\n", encoding="utf-8")
        (self.repo / "vendor").mkdir()
        (self.repo / "vendor" / "v.py").write_text("x = 2\n", encoding="utf-8")
        (self.repo / "readme.bin").write_bytes(b"\x00\x01\x02")
        (self.repo / "real.py").write_text("def ok(): return 1\n", encoding="utf-8")
        run_git(self.repo, "add", "-f", ".gitignore", "ignored.py", "vendor/v.py", "readme.bin", "real.py")
        commit_all(self.repo, "snap")
        (self.repo / "staged.py").write_text("def st(): return 2\n", encoding="utf-8")
        run_git(self.repo, "add", "staged.py")

        gs = git_snapshot(str(self.repo), "HEAD", Config(exclude=["vendor"]))
        self.assertIn("real.py", gs.files)
        self.assertNotIn("ignored.py", gs.files)
        idx_s = index_snapshot(str(self.repo), Config(exclude=["vendor"]))
        self.assertIn("staged.py", idx_s.files)
        ov_s = overlay_snapshot(gs, {"real.py": None, "added.py": b"def added(): return 3\n"}, label="ov")
        self.assertNotIn("real.py", ov_s.files)
        self.assertIn("added.py", ov_s.files)


class ArchitectureUncertaintyWorkspaceAndSliceBranchTests(TempRepoCase):
    def test_architecture_validation_uncertainty_scope_and_workspace_edges(self) -> None:
        from butterfly.architecture import evaluate_architecture, load_architecture_spec, parse_architecture_spec
        from butterfly.uncertainty import _assess_change_scope, _module_for_path
        from butterfly.workspace import find_workspace_manifest, load_workspace_manifest, write_workspace_manifest

        # Architecture spec error branches + rule evaluations
        for bad_payload in (
            ["not_dict"],
            {"schema_version": 1, "extra": 1},
            {"schema_version": 99},
            {"schema_version": 1, "layers": [{"name": ""}]},
            {"schema_version": 1, "layers": [{"name": "ok", "bad_key": 1}]},
            {"schema_version": 1, "layers": [{"name": "ok", "path_prefix": "a"}], "rules": ["not_dict"]},
            {"schema_version": 1, "rules": [{"id": "R1", "type": "unknown_rule"}]},
            {"schema_version": 1, "rules": [{"id": "R1", "type": "no_cycles", "severity": "fatal"}]},
            {"schema_version": 1, "rules": [{"id": "D", "type": "no_cycles"}, {"id": "D", "type": "no_cycles"}]},
            {"schema_version": 1, "rules": [{"id": "R1", "type": "forbid_dependency", "from": "bad_sel"}]},
        ):
            with self.assertRaises(ConfigError):
                parse_architecture_spec(bad_payload)

        with tempfile.TemporaryDirectory() as td:
            empty_arch = Path(td)
            self.assertEqual(load_architecture_spec(str(empty_arch)).rules, [])
            (empty_arch / ".butterfly").mkdir()
            (empty_arch / ".butterfly" / "architecture.json").write_text("{bad json", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_architecture_spec(str(empty_arch))

            # Workspace manifest error & discovery branches
            ws_dir = empty_arch / "ws"
            ws_dir.mkdir()
            with self.assertRaises(ConfigError):
                find_workspace_manifest(str(ws_dir))
            with self.assertRaises(ConfigError):
                find_workspace_manifest(str(ws_dir), "../outside.json")
            with self.assertRaises(ConfigError):
                find_workspace_manifest(str(ws_dir), "missing.json")
            (ws_dir / ".butterfly-workspace.json").write_text("{bad", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_workspace_manifest(str(ws_dir))
            (ws_dir / ".butterfly-workspace.json").unlink()
            repo_sub = ws_dir / "billing"
            repo_sub.mkdir()
            run_git(repo_sub, "init", "-q")
            (repo_sub / "pyproject.toml").write_text('[project]\nname = "billing-sdk"\n', encoding="utf-8")
            (repo_sub / "package.json").write_text('{"name": "@acme/billing"}', encoding="utf-8")
            written_ws = write_workspace_manifest(str(ws_dir))
            self.assertTrue(Path(written_ws).is_file())
            self.assertEqual(write_workspace_manifest(str(ws_dir), overwrite=False), written_ws)
            written_explicit = write_workspace_manifest(str(ws_dir), ["svc-x"], overwrite=True)
            self.assertIn("svc-x", Path(written_explicit).read_text(encoding="utf-8"))

        # Evaluate architecture selectors (scalar service, internal_only, allow_edge_kinds, layer miss)
        g = Graph("s_arch")
        n_pub = Node("fn:svc_a.pub", NodeKind.FUNCTION, "pub", "svc_a.pub", Location("svc_a/pub.py", 1), meta={"service": "a"})
        n_priv = Node("fn:svc_b.internal._h", NodeKind.FUNCTION, "_h", "svc_b.internal._h", Location("svc_b/internal/_h.py", 1), meta={"service": "b"})
        n_other = Node("fn:other.x", NodeKind.FUNCTION, "x", "other.x", Location("other/x.py", 1), meta={"service": "c"})
        for nd in (n_pub, n_priv, n_other):
            g.add_node(nd)
        g.add_edge(Edge(n_pub.id, n_priv.id, EdgeKind.CALLS, method="direct", resolution=Resolution.RESOLVED, confidence=Confidence.STATIC))
        g.add_edge(Edge(n_priv.id, n_other.id, EdgeKind.IMPORTS, method="direct", resolution=Resolution.RESOLVED, confidence=Confidence.STATIC))
        g.finalize()
        spec = parse_architecture_spec({
            "schema_version": 1,
            "layers": [{"name": "api", "path_prefix": "svc_a"}, {"name": "core", "path_prefix": "svc_b"}],
            "rules": [
                {"id": "FB", "type": "forbid_dependency", "from": {"service": "a"}, "to": {"service": "b", "internal_only": True}, "allow_edge_kinds": ["calls"]},
                {"id": "LY", "type": "layer_order", "allow_edge_kinds": ["imports"]},
                {"id": "SI", "type": "service_isolation", "allow_edge_kinds": ["calls"]},
                {"id": "PA", "type": "public_api_only", "to": {"service": "b"}, "allow_edge_kinds": ["imports"]},
                {"id": "CM", "type": "critical_module_guard", "to": {"path_prefix": "other"}},
            ],
        })
        ev_arch = evaluate_architecture(None, g, spec, change_set=ChangeSet(
            changes=[EntityChange(node_id="fn:missing.crit", category="entity_removed", side="old", node_kind="function", qualname="missing.crit", path="other/m.py", line=1, detail="removed")],
            file_changes=[],
            old_snapshot="o",
            new_snapshot="n",
        ))
        self.assertEqual(ev_arch["verdict"], "FAIL")

        # Uncertainty change-scope branches: parse_errors, unsupported_paths, star_import, old unresolved
        self.assertEqual(_module_for_path(None, "pkg/__init__.py"), "pkg")
        cs_empty = ChangeSet(changes=[], file_changes=[], old_snapshot="o", new_snapshot="n")
        sc_none = _assess_change_scope(
            new_graph=g, old_graph=None, change_set=cs_empty, findings=[],
            blocking_unresolved=[{"category": "star_import", "path": "x/a.py", "enclosing": "x.a", "expression": "from y import *"}],
            old_unresolved=[], parse_errors=[{"path": "broken.py"}], unsupported_paths=["docs/a.rs"],
            truncated=False, truncation_reasons=[],
        )
        self.assertEqual(sc_none["change_status"], "COMPLETE")

        cs_sem = ChangeSet(
            changes=[EntityChange(node_id=n_pub.id, category="signature_changed", side="both", node_kind="function", qualname="svc_a.pub", path="svc_a/pub.py", line=1, detail="changed")],
            file_changes=[],
            old_snapshot="o",
            new_snapshot="n",
        )
        sc_rel = _assess_change_scope(
            new_graph=g, old_graph=g, change_set=cs_sem, findings=[],
            blocking_unresolved=[
                {"category": "star_import", "path": "svc_a/star.py", "enclosing": "svc_a.star", "expression": "from svc_a import *"},
                {"category": "star_import", "path": "disjoint/star.py", "enclosing": "disjoint.star", "expression": "from zz import *"},
            ],
            old_unresolved=[
                {"category": "unresolved_call", "path": "svc_a/pub.py", "enclosing": "svc_a.pub", "expression": "f()", "snapshot": "old", "candidates": [n_pub.id]},
                {"category": "unresolved_call", "path": "other/c.py", "enclosing": "other.c", "expression": "g()", "snapshot": "old", "candidates": [n_pub.id]},
            ],
            parse_errors=[{"path": "svc_a/pub.py"}, {"path": "other/bad.py"}],
            unsupported_paths=["svc_a/native.rs", "unrelated/native.go"],
            truncated=False, truncation_reasons=[],
        )
        self.assertEqual(sc_rel["change_status"], "PARTIAL")

        # Fusion node matching + unmapped/conflicting/test evidence branches & slice error/source branches
        from butterfly.evidence import parse_evidence_text
        from butterfly.impact import ImpactReport

        g_fus = Graph("sf")
        n_fn = Node("fn:svc::a.sub.fn", NodeKind.FUNCTION, "fn", "svc::a.sub.fn", Location("a.py", 5))
        n_other = Node("fn:svc::a.other", NodeKind.FUNCTION, "other", "svc::a.other", Location("b.py", 5))
        g_fus.add_node(n_fn)
        g_fus.add_node(n_other)
        g_fus.add_node(Node("test:tests.test_a.test_1", NodeKind.TEST, "test_1", "tests.test_a.test_1", Location("tests/test_a.py", 1)))
        g_fus.add_edge(Edge(n_fn.id, n_other.id, EdgeKind.CALLS, method="direct", resolution=Resolution.RESOLVED, confidence=Confidence.STATIC))
        g_fus.finalize()
        self.assertEqual(_find_node(g_fus, "sub.fn").id, "fn:svc::a.sub.fn")
        self.assertEqual(_find_node(g_fus, "a.sub.fn").id, "fn:svc::a.sub.fn")
        ev_bad = parse_evidence_text(
            json.dumps({
                "meta": {"artifact_id": "EV-B1"},
                "files": {"missing_file.py": {"executed_lines": [1], "contexts": {"1": ["tests/test_a.py::test_1"]}}},
            }),
            str(self.repo),
            fmt="coverage-json",
        )
        ev_sdeps = parse_evidence_text(
            json.dumps({
                "dependencies": [
                    {"caller": "", "callee": "x"},
                    {"caller": "a.sub.fn", "callee": "a.other", "count": 2},
                    {"caller": "a.sub.fn", "endpoint": "POST /orders"},
                ]
            }),
            str(self.repo),
            fmt="service-deps",
        )
        ev_trace = parse_evidence_text(
            json.dumps({
                "meta": {"artifact_id": "EV-T1"},
                "spans": [
                    {"spanId": "s1", "function": "a.sub.fn", "test_id": "tests.test_a.test_1"},
                    {"spanId": "s2", "function": "a.sub.fn", "test_id": "tests.test_a.test_1"},
                    {"spanId": "s3", "file": "a.py", "line": 5},
                ],
            }),
            str(self.repo),
            fmt="otel",
        )
        fus_rep = fuse_evidence(
            g_fus,
            g_fus,
            cs_empty,
            ImpactReport(findings=[], summary={}),
            [ev_bad, ev_sdeps, ev_trace],
            head_sha=None,
        )
        self.assertIn("active_artifacts", fus_rep.to_dict()["summary"])

        # build_evidence_slice UsageErrors
        from butterfly.errors import UsageError
        with tempfile.TemporaryDirectory() as td_sl:
            with self.assertRaises(UsageError):
                engine.build_evidence_slice(td_sl, "IMPACT-0001")
            (Path(td_sl) / ".butterfly").mkdir()
            (Path(td_sl) / ".butterfly" / "last-analysis.json").write_text('{"impact":{"findings":[]}}', encoding="utf-8")
            with self.assertRaises(UsageError):
                engine.build_evidence_slice(td_sl, "IMPACT-NOPE")

        # Swagger YAML note + Swagger JSON endpoint parsing in engine
        (self.repo / "swagger.yaml").write_text("openapi: 3.0.0\n", encoding="utf-8")
        (self.repo / "swagger.json").write_text(
            '{"openapi":"3.0.3","paths":{"/ping":{"get":{"responses":{"200":{"description":"ok"}}}}}}',
            encoding="utf-8",
        )
        run_git(self.repo, "add", "swagger.yaml", "swagger.json")
        commit_all(self.repo, "swagger1")
        (self.repo / "swagger.json").write_text(
            '{"openapi":"3.0.3","paths":{"/ping":{"get":{"responses":{"200":{"description":"ok"}}}},"/pong":{"post":{"responses":{"201":{"description":"new"}}}}}}',
            encoding="utf-8",
        )
        commit_all(self.repo, "swagger2")
        res_sw = engine.analyze_repository(str(self.repo), mode="base-head", base="HEAD~1", head="HEAD")
        self.assertIn("YAML API contract", json.dumps(res_sw.document))


class PyExtractResolveAndCliEdgeBranchTests(TempRepoCase):
    def test_pyextract_constructs_unresolved_bases_slice_snippets_and_cli_formats(self) -> None:
        import contextlib
        import io
        from butterfly import cli

        (self.repo / "pkg").mkdir(exist_ok=True)
        (self.repo / "pkg" / "__init__.py").write_text("", encoding="utf-8")
        (self.repo / "pkg" / "rich.py").write_text(
            "import json\n"
            "def helper(x=1):\n"
            "    return x + 1\n"
            "def dec(*a, **kw):\n"
            "    return lambda fn: fn\n"
            "class AppSettings:\n"
            "    timeout: int = 30\n"
            "    mode = 'prod'\n"
            "    uninitialized: str\n"
            "class Outer:\n"
            "    class Inner:\n"
            "        def m(self): return helper()\n"
            "    @dec('pos', tags=['a', 'b'], flag=True, **{'extra': 1})\n"
            "    def __init__(self, items):\n"
            "        self.dep: int = helper()\n"
            "        self.no_val: str\n"
            "        self.fn = lambda *a, d=helper(), **kw: [x for x in items if x > 0]\n"
            "class ExtSub(json.JSONEncoder):\n"
            "    pass\n"
            "class MissingSub(NoSuchBase):\n"
            "    pass\n",
            encoding="utf-8",
        )
        (self.repo / "pkg" / "caller.py").write_text(
            "from pkg.rich import helper\n"
            "def run():\n"
            "    return helper(2)\n",
            encoding="utf-8",
        )
        (self.repo / "tests").mkdir(exist_ok=True)
        (self.repo / "tests" / "test_rich.py").write_text(
            "from pkg.caller import run\n"
            "def test_run():\n"
            "    assert run() == 3\n",
            encoding="utf-8",
        )
        run_git(self.repo, "add", ".")
        commit_all(self.repo, "rich1")

        # Edit helper signature so impact findings, snippets, markdown/sarif report, diff, and cache/coverage CLI run
        (self.repo / "pkg" / "rich.py").write_text(
            (self.repo / "pkg" / "rich.py").read_text(encoding="utf-8").replace("def helper(x=1):", "def helper(x=1, y=2):"),
            encoding="utf-8",
        )

        def _cli(*argv: str) -> int:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return cli.main(list(argv))

        self.assertEqual(_cli("--version"), cli.EXIT_OK)
        self.assertEqual(_cli(), cli.EXIT_USAGE)
        self.assertEqual(_cli("--path", str(self.repo), "analyze", "--working-tree", "--format", "json"), cli.EXIT_OK)
        self.assertEqual(_cli("--path", str(self.repo), "report", "--format", "markdown"), cli.EXIT_OK)
        self.assertEqual(_cli("--path", str(self.repo), "report", "--format", "sarif"), cli.EXIT_OK)
        self.assertEqual(_cli("--path", str(self.repo), "diff", "--working-tree", "--format", "human"), cli.EXIT_OK)
        self.assertEqual(_cli("--path", str(self.repo), "coverage"), cli.EXIT_OK)
        self.assertEqual(_cli("--path", str(self.repo), "cache", "status"), cli.EXIT_OK)
        self.assertEqual(_cli("--path", str(self.repo), "cache", "clear"), cli.EXIT_OK)
        self.assertEqual(_cli("--path", str(self.repo), "impact", "--symbol", "no.such.sym", "--format", "json"), cli.EXIT_INCOMPLETE)
        self.assertEqual(_cli("--path", str(self.repo), "impact", "--file", "pkg/rich.py"), cli.EXIT_OK)

        sl = engine.build_evidence_slice(str(self.repo), "IMPACT-0001", include_source=True, context_lines=2)
        self.assertEqual(sl["impact_id"], "IMPACT-0001")
        self.assertTrue(len(sl["source_snippets"]) >= 1)


class StoreFailureFusionConflictAndResolveBranchTests(TempRepoCase):
    def test_store_closed_and_mid_flight_db_errors_plus_fusion_service_conflict(self) -> None:
        from butterfly.errors import CacheError
        from butterfly.evidence import parse_evidence_text
        from butterfly.impact import ImpactReport
        from butterfly.pyextract import FileFacts
        from butterfly.store import FactCache, cache_status, clear

        with tempfile.TemporaryDirectory() as td:
            rdir = Path(td)
            self.assertFalse(cache_status(str(rdir), config_fingerprint="fp")["exists"])

            fc = FactCache(str(rdir), config_fingerprint="fp")
            ff = FileFacts(path="a.py", module="a", status="ok", content_hash="h1")
            fc.put(ff)  # non-batch commit path
            self.assertEqual(fc.prune({"a.py"}), 0)
            self.assertIsNotNone(fc.get("a.py", "h1"))

            # Drop file_facts mid-session to force DatabaseError paths cleanly
            assert fc._connection is not None
            fc._connection.execute("DROP TABLE file_facts")
            fc._connection.commit()
            self.assertIsNone(fc.get("a.py", "h1"))
            fc.put(ff)
            fc.begin_batch()
            fc.commit_batch()
            self.assertEqual(fc.prune(set()), 0)
            st_bad = fc.status()
            self.assertIsNone(st_bad["entries"])
            self.assertTrue(any(d["code"] == "W_CACHE_WRITE_FAILED" for d in fc.diagnostics))

            fc.close()
            self.assertIsNone(fc.get("a.py", "h1"))
            fc.put(ff)
            self.assertEqual(fc.prune(set()), 0)
            fc.commit_batch()

            with mock.patch("os.path.basename", side_effect=lambda p: "wrong" if p.endswith("cache.sqlite3") else ".butterfly"):
                with self.assertRaises(CacheError):
                    clear(str(rdir))

        # Evidence bad contexts + file hashes + Fusion service_endpoint_owner_mismatch
        g = Graph("s_end")
        ep = Node(
            "ep:orders::POST /orders",
            NodeKind.ENDPOINT,
            "POST /orders",
            "orders::POST /orders",
            Location("orders/api.py", 4),
            meta={"service": "orders"},
        )
        fn = Node(
            "fn:orders::api.create",
            NodeKind.FUNCTION,
            "create",
            "orders::api.create",
            Location("orders/api.py", 5),
            meta={"service": "orders"},
        )
        caller = Node("fn:gw::web.post", NodeKind.FUNCTION, "post", "gw::web.post", Location("gw/web.py", 2), meta={"service": "gw"})
        g.add_node(ep)
        g.add_node(fn)
        g.add_node(caller)
        g.add_edge(Edge(fn.id, ep.id, EdgeKind.EXPOSES_API, method="route", resolution=Resolution.RESOLVED, confidence=Confidence.STATIC))
        g.add_edge(Edge(caller.id, fn.id, EdgeKind.CALLS, method="direct", resolution=Resolution.RESOLVED, confidence=Confidence.STATIC))
        g.finalize()

        ev = parse_evidence_text(
            json.dumps({
                "files": {
                    "orders/api.py": {
                        "hash": "abc123",
                        "executed_lines": [4, 5],
                        "contexts": {"bad_line": ["t.py"], "4": "not_list", "5": ["", "../escape.py", "tests/t.py::ok"]},
                    },
                    "missing/no.py": "not_dict",
                },
                "dependencies": [
                    {"caller": "gw.web.post", "callee": "billing", "endpoint": "POST /orders"},
                    {"caller": "external.worker", "callee": "orders", "endpoint": "POST /orders"},
                ],
            }),
            str(self.repo),
            fmt="auto",
        )
        cs = ChangeSet(
            changes=[EntityChange(node_id=ep.id, category="contract_changed", side="both", node_kind="endpoint", qualname="orders::POST /orders", path="orders/api.py", line=4, detail="changed")],
            file_changes=[],
            old_snapshot="o",
            new_snapshot="n",
        )
        frep = fuse_evidence(g, g, cs, ImpactReport(findings=[], summary={}), [ev], head_sha=None)
        fdoc = frep.to_dict()
        self.assertTrue(any(c["kind"] == "service_endpoint_owner_mismatch" for c in fdoc["conflicts"]))
        self.assertTrue(any(gap["caller"] == "external.worker" for gap in fdoc["runtime_only_impacts"]))

        # Audit regression: schema removal MUST NOT propagate via EdgeKind.DEFINES to Migration
        from butterfly.impact import analyze as impact_analyze

        g_mig = Graph("sm")
        mig = Node("mig:m1", NodeKind.MIGRATION, "migrations.001", "001", Location("migrations/001.sql", 1))
        col = Node("col:items.old_col", NodeKind.COLUMN, "old_col", "items.old_col", Location("migrations/001.sql", 2))
        g_mig.add_node(mig)
        g_mig.add_node(col)
        g_mig.add_edge(Edge(mig.id, col.id, EdgeKind.DEFINES, method="sql_ddl", resolution=Resolution.RESOLVED, confidence=Confidence.STATIC))
        g_mig.finalize()
        cs_col = ChangeSet(
            changes=[EntityChange(node_id=col.id, category="schema_object_removed", side="old", node_kind="column", qualname="items.old_col", path="migrations/001.sql", line=2, detail="dropped")],
            file_changes=[],
            old_snapshot="sm",
            new_snapshot="sm2",
        )
        rep_mig = impact_analyze(g_mig, g_mig, cs_col)
        self.assertFalse(any(f.affected.id == mig.id for f in rep_mig.findings))

        # Audit regression: workspace ambiguous_package_owner forces PARTIAL cleanly
        from butterfly.workspace import analyze_workspace

        with tempfile.TemporaryDirectory() as tws:
            wroot = Path(tws) / "ambws"
            wroot.mkdir()
            for rname in ("lib1", "lib2", "app"):
                rp = wroot / rname
                rp.mkdir()
                run_git(rp, "init", "-q")
                run_git(rp, "config", "user.name", "Dev")
                run_git(rp, "config", "user.email", "dev@example.com")
                if rname in ("lib1", "lib2"):
                    (rp / "pyproject.toml").write_text('[project]\nname = "dup_sdk"\n', encoding="utf-8")
                    (rp / "mod.py").write_text("x = 1\n", encoding="utf-8")
                else:
                    (rp / "native.rs").write_text("fn main() {}\n", encoding="utf-8")
                    (rp / "use_sdk.py").write_text("import dup_sdk\n", encoding="utf-8")
                run_git(rp, "add", ".")
                commit_all(rp, "init")
            (wroot / ".butterfly-workspace.json").write_text(
                json.dumps({
                    "schema_version": 1,
                    "name": "amb-ws",
                    "repositories": [
                        {"id": "lib1", "path": "lib1", "required": True},
                        {"id": "lib2", "path": "lib2", "required": True},
                        {"id": "app", "path": "app", "required": True},
                    ],
                }),
                encoding="utf-8",
            )
            ws_res = analyze_workspace(str(wroot), mode="working-tree", use_cache=False)
            self.assertEqual(ws_res["status"], "PARTIAL")
            codes = {item["code"] for item in ws_res["limitations"]}
            self.assertIn("UNSUPPORTED_LANGUAGES", codes)
            self.assertIn("AMBIGUOUS_PACKAGE_OWNER", codes)


class ResolveInternalBranchCompletionTests(TempRepoCase):
    def test_resolve_ts_checker_target_and_module_chain_and_attr_branches(self) -> None:
        from butterfly.pyextract import CallFact
        from butterfly.resolve import Binding, _Builder

        (self.repo / "pkg").mkdir(exist_ok=True)
        (self.repo / "pkg" / "__init__.py").write_text("", encoding="utf-8")
        (self.repo / "pkg" / "sub.py").write_text(
            "def leaf():\n"
            "    return 1\n"
            "class Box:\n"
            "    pass\n"
            "ALIAS = Box\n"
            "class Maker:\n"
            "    def __init__(self):\n"
            "        self.dep: Helper = Helper()\n"
            "    def constructor(self):\n"
            "        return self\n"
            "    def act(self):\n"
            "        return self.dep.ping()\n"
            "class Helper:\n"
            "    def ping(self):\n"
            "        return 2\n"
            "class BadAnnHolder:\n"
            "    def __init__(self):\n"
            "        self.bad: NoSuchType = 1\n"
            "def outer():\n"
            "    class NestedCls:\n"
            "        def run(self):\n"
            "            return 3\n"
            "    def use_it():\n"
            "        return NestedCls.run()\n"
            "    return use_it()\n",
            encoding="utf-8",
        )
        run_git(self.repo, "add", ".")
        commit_all(self.repo, "resolve branches")

        snap = fs_snapshot(str(self.repo), Config())
        built = build_graph(snap)
        gb = _Builder(snap, [], 1000)
        gb._create_modules(built.facts)
        gb._create_symbols()
        gb._resolve_imports()

        # _resolve_ts_checker_target fallback branches
        call_empty = CallFact(
            enclosing="pkg.sub", enclosing_class=None, parts=["x"], lineno=1,
            local_names=[], positional_strings=[], n_args=0, keywords=[],
        )
        self.assertIsNone(gb._resolve_ts_checker_target(call_empty))

        call_member = CallFact(
            enclosing="pkg.sub", enclosing_class=None, parts=["m", "act"], lineno=1,
            local_names=[], positional_strings=[], n_args=0, keywords=[],
            resolved_target={"path": "./pkg/sub.py", "lineno": 999, "name": "act", "parent_name": "Maker", "is_ctor": False},
        )
        cand_member = gb._resolve_ts_checker_target(call_member)
        self.assertIsNotNone(cand_member)
        self.assertEqual(cand_member.method, "ts_typechecker")

        call_ctor_parent = CallFact(
            enclosing="pkg.sub", enclosing_class=None, parts=["Maker"], lineno=1,
            local_names=[], positional_strings=[], n_args=0, keywords=[],
            resolved_target={"path": "pkg/sub.py", "lineno": 999, "name": "Maker", "parent_name": "Maker", "is_ctor": True},
        )
        self.assertIsNotNone(gb._resolve_ts_checker_target(call_ctor_parent))

        call_ctor_noparent = CallFact(
            enclosing="pkg.sub", enclosing_class=None, parts=["Maker"], lineno=1,
            local_names=[], positional_strings=[], n_args=0, keywords=[],
            resolved_target={"path": "pkg/sub.py", "lineno": 999, "name": "Maker", "parent_name": None, "is_ctor": True},
        )
        self.assertIsNotNone(gb._resolve_ts_checker_target(call_ctor_noparent))

        call_top = CallFact(
            enclosing="pkg.sub", enclosing_class=None, parts=["leaf"], lineno=1,
            local_names=[], positional_strings=[], n_args=0, keywords=[],
            resolved_target={"path": "pkg/sub.py", "lineno": 999, "name": "leaf", "parent_name": None, "is_ctor": False},
        )
        self.assertIsNotNone(gb._resolve_ts_checker_target(call_top))

        call_miss = CallFact(
            enclosing="pkg.sub", enclosing_class=None, parts=["nope"], lineno=1,
            local_names=[], positional_strings=[], n_args=0, keywords=[],
            resolved_target={"path": "pkg/sub.py", "lineno": 999, "name": "missing_fn", "parent_name": None, "is_ctor": False},
        )
        self.assertIsNone(gb._resolve_ts_checker_target(call_miss))

        # _follow_export default / submodule / external / missing
        self.assertIsNone(gb._follow_export("no.such.mod", "x"))
        self.assertEqual(gb._follow_export("pkg", "sub").kind, "module")
        gb.modules["pkg"].bindings["ext_sym"] = Binding("external", "ext.pkg.sym")
        self.assertEqual(gb._follow_export("pkg", "ext_sym").kind, "external")
        gb.modules["pkg.sub"].facts.exports = [{"is_default": True, "target": "leaf"}]
        self.assertEqual(gb._follow_export("pkg.sub", "default").kind, "symbol")

        # _resolve_module_chain external, self, submodule walk, reexport, unknown attr
        self.assertEqual(gb._resolve_module_chain("nonexistent.mod", []).kind, "external")
        self.assertEqual(gb._resolve_module_chain("pkg.sub", []).kind, "ok")
        self.assertEqual(gb._resolve_module_chain("pkg", ["sub"]).kind, "ok")
        self.assertEqual(gb._resolve_module_chain("pkg", ["sub", "leaf"]).kind, "ok")
        self.assertEqual(gb._resolve_module_chain("pkg", ["ext_sym"]).kind, "external")
        gb.modules["pkg"].bindings["re_sub"] = Binding("module", "pkg.sub")
        self.assertEqual(gb._resolve_module_chain("pkg", ["re_sub", "leaf"]).kind, "ok")
        self.assertEqual(gb._resolve_module_chain("pkg", ["unknown_attr"]).kind, "unresolved_attribute")

        # _resolve_nested_definition nested class chain + _resolve_instance_attr_chain + constant alias tail
        nested_cand = gb._resolve_nested_definition("pkg.sub.outer.use_it", "NestedCls", ["run"], "pkg.sub")
        self.assertIsNotNone(nested_cand)
        self.assertEqual(nested_cand.method, "nested_scope_resolution")
        self.assertEqual(gb._resolve_module_chain("pkg.sub", ["ALIAS"]).kind, "ok")
        self.assertEqual(gb._resolve_module_chain("pkg.sub", ["ALIAS", "missing"]).kind, "instance_attribute")
        self.assertEqual(gb._resolve_module_chain("pkg.sub", ["leaf", "missing"]).reason, "attribute_on_non_class")
        attr_ok = gb._resolve_instance_attr_chain("pkg.sub.Maker", "dep", ["ping"], module_name="pkg.sub")
        self.assertIsNotNone(attr_ok)
        self.assertEqual(attr_ok.kind, "ok")
        self.assertIsNone(gb._resolve_instance_attr_chain("pkg.sub.BadAnnHolder", "bad", ["ping"], module_name="pkg.sub"))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
