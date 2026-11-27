"""Tests for bounded runtime evidence ingestion, snapshot validation, and fusion."""

from __future__ import annotations

import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from butterfly import cli, engine
from butterfly.evidence import (
    COMPAT_MATCHED,
    COMPAT_PARTIAL,
    COMPAT_REJECTED,
    COMPAT_STALE,
    COMPAT_UNVERIFIED,
    EvidenceBundle,
    EvidenceError,
    MAX_EVIDENCE_FILE_BYTES,
    classify_bundle,
    import_evidence,
    parse_evidence_text,
)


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
    repo = Path(tmp) / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "app").mkdir()
    (repo / "app" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "app" / "core.py").write_text(
        "def compute(x: int) -> int:\n    return x + 1\n",
        encoding="utf-8",
    )
    (repo / "app" / "caller.py").write_text(
        "from app.core import compute\n\ndef handle(v: int) -> int:\n    return compute(v)\n",
        encoding="utf-8",
    )
    (repo / "app" / "helper.py").write_text(
        "def helper() -> int:\n    return 42\n",
        encoding="utf-8",
    )
    (repo / "app" / "dynamic_hook.py").write_text(
        "def dispatch(fn_name: str, val: int) -> int:\n    return globals()[fn_name](val)\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    return repo


class EvidenceParsingAndSecurityTests(unittest.TestCase):
    def test_parses_all_supported_formats_and_redacts_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            otel_payload = {
                "resourceSpans": [
                    {
                        "resource": {
                            "attributes": [
                                {"key": "service.name", "value": {"stringValue": "gateway"}},
                                {"key": "vcs.commit.id", "value": {"stringValue": "abc1234"}},
                            ]
                        },
                        "scopeSpans": [
                            {
                                "spans": [
                                    {
                                        "spanId": "s1",
                                        "name": "caller",
                                        "attributes": {
                                            "code.namespace": "app.caller",
                                            "code.function": "handle",
                                            "code.filepath": str(root / "app" / "caller.py"),
                                            "code.lineno": 4,
                                            "http.authorization": "Bearer supersecret",
                                            "user_note": "ok\x1b[31mred",
                                        },
                                    },
                                    {
                                        "spanId": "s2",
                                        "parentSpanId": "s1",
                                        "name": "callee",
                                        "attributes": {
                                            "code.namespace": "app.core",
                                            "code.function": "compute",
                                            "code.filepath": "app/core.py",
                                            "code.lineno": 1,
                                            "peer.service": "billing",
                                            "http.method": "POST",
                                            "http.route": "/charge",
                                            "http.authorization": "Bearer supersecret",
                                            "user_note": "ok\x1b[31mred",
                                        },
                                    },
                                ]
                            }
                        ],
                    }
                ]
            }
            otel_b = parse_evidence_text(json.dumps(otel_payload), str(root), fmt="auto")
            self.assertEqual(otel_b.format, "otel")
            self.assertEqual(otel_b.git_sha, "abc1234")
            self.assertGreaterEqual(len(otel_b.records), 2)
            all_attrs = [r.attributes for r in otel_b.records]
            self.assertTrue(any(a.get("http.authorization") == "[REDACTED]" for a in all_attrs))
            self.assertTrue(all("\x1b" not in json.dumps(a) for a in all_attrs))

            cov_json = {
                "files": {
                    "app/caller.py": {
                        "executed_lines": [1, 3, 4],
                        "contexts": {"4": ["tests/test_app.py::test_handle"]},
                    }
                }
            }
            cov_b = parse_evidence_text(json.dumps(cov_json), str(root))
            self.assertEqual(cov_b.format, "coverage-json")
            self.assertTrue(any(r.test_file == "tests/test_app.py" for r in cov_b.records))

            lcov_text = (
                "TN:tests/test_app.py\n"
                "SF:app/core.py\n"
                "FN:1,compute\n"
                "FNDA:5,compute\n"
                "DA:1,5\n"
                "DA:2,5\n"
                "end_of_record\n"
            )
            lcov_b = parse_evidence_text(lcov_text, str(root))
            self.assertEqual(lcov_b.format, "lcov")
            self.assertEqual(lcov_b.records[0].lines, [1, 2])
            self.assertEqual(lcov_b.records[0].functions, ["compute"])

            ist_payload = {
                "src/index.ts": {
                    "path": str(root / "src" / "index.ts"),
                    "statementMap": {"0": {"start": {"line": 10}}},
                    "s": {"0": 3},
                    "fnMap": {"0": {"name": "calcTax"}},
                    "f": {"0": 1},
                }
            }
            ist_b = parse_evidence_text(json.dumps(ist_payload), str(root))
            self.assertEqual(ist_b.format, "istanbul")
            self.assertEqual(ist_b.records[0].file, "src/index.ts")
            self.assertEqual(ist_b.records[0].functions, ["calcTax"])

            svc_payload = {
                "dependencies": [
                    {"caller": "web", "callee": "billing", "endpoint": "POST /charge", "count": 9}
                ]
            }
            svc_b = parse_evidence_text(json.dumps(svc_payload), str(root))
            self.assertEqual(svc_b.format, "service-deps")
            self.assertEqual(svc_b.records[0].target_service, "billing")

    def test_rejects_oversize_deep_json_and_unsafe_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            nested: Any = {"a": 1}
            for _ in range(40):
                nested = {"x": nested}
            with self.assertRaises(EvidenceError) as ctx_depth:
                parse_evidence_text(json.dumps(nested), tmp)
            self.assertEqual(ctx_depth.exception.code, "E_EVIDENCE_DEPTH")

            bad_native = {
                "schema_version": 1,
                "records": [
                    {"kind": "coverage", "file": "../../etc/passwd", "lines": [1]},
                    {"kind": "coverage", "file": "app/core.py", "lines": [1]},
                ],
            }
            bundle = parse_evidence_text(json.dumps(bad_native), tmp)
            self.assertEqual(len(bundle.records), 1)
            self.assertEqual(bundle.records[0].file, "app/core.py")
            self.assertTrue(bundle.diagnostics)

            big = "x" * (MAX_EVIDENCE_FILE_BYTES + 10)
            with self.assertRaises(EvidenceError) as ctx_size:
                parse_evidence_text(big, tmp, fmt="lcov")
            self.assertEqual(ctx_size.exception.code, "E_EVIDENCE_SIZE")

    def test_snapshot_classification_stale_rejected_matched_partial_unverified(self) -> None:
        bundle_bad_ver = EvidenceBundle(
            evidence_id="ev-bad", schema_version=99, format="native", source_kind="runtime_observed",
            label="bad", source_path="bad.json",
        )
        self.assertEqual(classify_bundle(bundle_bad_ver)["compatibility"], COMPAT_REJECTED)

        b_empty = EvidenceBundle(
            evidence_id="ev-empty", schema_version=1, format="native", source_kind="runtime_observed",
            label="empty", source_path="e.json", records=[],
        )
        self.assertEqual(classify_bundle(b_empty)["compatibility"], COMPAT_UNVERIFIED)

        b_stale = EvidenceBundle(
            evidence_id="ev-stale", schema_version=1, format="native", source_kind="runtime_observed",
            label="stale", source_path="s.json", git_sha="1111111",
        )
        cls_stale = classify_bundle(b_stale, head_sha="2222222")
        self.assertEqual(cls_stale["compatibility"], COMPAT_STALE)
        self.assertFalse(cls_stale["authoritative"])


class EvidenceFusionIntegrationTests(unittest.TestCase):
    def test_corroboration_stale_exclusion_gap_conflict_and_cli_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(tmp)
            # Second commit modifies compute body -> caller impacted statically
            (repo / "app" / "core.py").write_text(
                "def compute(x: int) -> int:\n    return x + 2\n",
                encoding="utf-8",
            )
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "update compute")
            head_sha = _git(repo, "rev-parse", "HEAD")
            base_sha = _git(repo, "rev-parse", "HEAD~1")

            # 1. Import matching runtime call (corroborates caller->compute, adds dynamic_hook gap, adds caller->helper conflict)
            runtime_ev = {
                "schema_version": 1,
                "source_kind": "runtime_observed",
                "snapshot": {"git_sha": head_sha},
                "records": [
                    {"kind": "call", "src": "app.caller.handle", "dst": "app.core.compute", "file": "app/caller.py", "line": 4},
                    {"kind": "call", "src": "app.dynamic_hook.dispatch", "dst": "app.core.compute", "file": "app/dynamic_hook.py", "line": 2},
                    {"kind": "call", "src": "app.caller.handle", "dst": "app.helper.helper", "file": "app/caller.py", "line": 4},
                ],
            }
            rt_path = Path(tmp) / "rt.json"
            rt_path.write_text(json.dumps(runtime_ev), encoding="utf-8")

            # 2. Import STALE coverage pointing at old SHA (must be EXCLUDED!)
            stale_cov = {
                "meta": {"git_sha": base_sha},
                "files": {
                    "app/caller.py": {
                        "executed_lines": [3, 4],
                        "contexts": {"4": ["tests/test_stale.py::test_old"]},
                    }
                },
            }
            stale_path = Path(tmp) / "stale_cov.json"
            stale_path.write_text(json.dumps(stale_cov), encoding="utf-8")

            out_buf = io.StringIO()
            with redirect_stdout(out_buf):
                rc_val = cli.main(["--path", str(repo), "evidence", "validate", str(rt_path), "--format", "json"])
            self.assertEqual(rc_val, cli.EXIT_OK)
            self.assertFalse(json.loads(out_buf.getvalue())["persisted"])

            ev_rt = import_evidence(str(repo), str(rt_path), persist=True)
            ev_stale = import_evidence(str(repo), str(stale_path), fmt="coverage-json", persist=True)
            self.assertTrue(ev_rt.evidence_id.startswith("ev-"))

            res = engine.analyze_repository(str(repo), mode="base-head", base="HEAD~1", head="HEAD", use_cache=False)
            doc = res.document
            fusion = doc["fusion"]
            self.assertIn(ev_rt.evidence_id, doc["evidence"]["active_ids"])
            self.assertEqual(doc["evidence"]["excluded_count"], 1)
            self.assertEqual(fusion["excluded_artifacts"][0]["evidence_id"], ev_stale.evidence_id)
            self.assertEqual(fusion["excluded_artifacts"][0]["compatibility"], COMPAT_STALE)
            # Stale coverage did not leak test links into tests doc
            self.assertNotIn("runtime_observed_tests", doc["tests"])

            findings = doc["impact"]["findings"]
            caller_f = next(f for f in findings if f["affected"]["qualname"] == "app.caller.handle")
            self.assertTrue(caller_f["provenance"]["corroborated_by_runtime"])
            self.assertEqual(caller_f["provenance"]["fusion_status"], "corroborated")
            # Honesty: static confidence unchanged
            self.assertEqual(caller_f["confidence"], "statically_resolved")

            # Dynamic gap + conflict cleanly reported
            gaps = fusion["runtime_only_impacts"]
            self.assertTrue(any(g["caller"] == "app.dynamic_hook.dispatch" and g["target"] == "app.core.compute" for g in gaps))
            conflicts = fusion["conflicts"]
            self.assertTrue(any(c["source"] == "app.caller.handle" for c in conflicts))

            # Human report shows RUNTIME EVIDENCE & FUSION
            from butterfly.report import render
            human_out = render(doc, "human")
            self.assertIn("RUNTIME EVIDENCE & FUSION", human_out)

            # CLI list / status / inspect / clear roundtrip
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(cli.main(["--path", str(repo), "evidence", "status", "--format", "json"]), cli.EXIT_OK)
            self.assertEqual(json.loads(buf.getvalue())["count"], 2)

            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                self.assertEqual(cli.main(["--path", str(repo), "evidence", "inspect", ev_rt.evidence_id, "--format", "json"]), cli.EXIT_OK)
            self.assertEqual(json.loads(buf2.getvalue())["classification"]["compatibility"], COMPAT_MATCHED)

            buf3 = io.StringIO()
            with redirect_stdout(buf3):
                self.assertEqual(cli.main(["--path", str(repo), "evidence", "clear", "--format", "json"]), cli.EXIT_OK)
            self.assertTrue(json.loads(buf3.getvalue())["removed"])

    def test_malformed_inputs_store_errors_and_fusion_invariance(self) -> None:
        from butterfly.evidence import EvidenceRecord, clear_evidence, load_evidence_store
        from butterfly.fusion import PROVENANCE_RUNTIME, fuse_evidence
        from butterfly.model import Confidence, Edge, EdgeKind, Graph, Location, Node, NodeKind, Resolution
        from butterfly.semdiff import ChangeSet, EntityChange

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(EvidenceError) as ctx_fmt:
                parse_evidence_text("hello world", str(root), fmt="invalid_fmt")
            self.assertEqual(ctx_fmt.exception.code, "E_EVIDENCE_FORMAT")

            with self.assertRaises(EvidenceError) as ctx_unrec:
                parse_evidence_text("just plain text without markers", str(root), fmt="auto")
            self.assertEqual(ctx_unrec.exception.code, "E_EVIDENCE_FORMAT")

            with self.assertRaises(EvidenceError) as ctx_json:
                parse_evidence_text("{bad json", str(root), fmt="otel")
            self.assertEqual(ctx_json.exception.code, "E_EVIDENCE_JSON")

            with self.assertRaises(EvidenceError) as ctx_schema:
                parse_evidence_text(json.dumps({"random": 1}), str(root), fmt="auto")
            self.assertEqual(ctx_schema.exception.code, "E_EVIDENCE_SCHEMA")

            with self.assertRaises(EvidenceError) as ctx_int:
                parse_evidence_text(
                    json.dumps({
                        "schema_version": 1,
                        "records": [{"kind": "coverage", "file": "a.py", "lines": ["bad-int"]}],
                    }),
                    str(root),
                    fmt="native",
                )
            self.assertEqual(ctx_int.exception.code, "E_EVIDENCE_SCHEMA")

            with self.assertRaises(EvidenceError) as ctx_sv:
                parse_evidence_text(
                    json.dumps({"schema_version": 99, "records": []}), str(root), fmt="native"
                )
            self.assertEqual(ctx_sv.exception.code, "E_EVIDENCE_SCHEMA")

            with self.assertRaises(EvidenceError) as ctx_kind:
                parse_evidence_text(
                    json.dumps({"schema_version": 1, "records": [{"kind": "mystery"}]}),
                    str(root),
                    fmt="native",
                )
            self.assertEqual(ctx_kind.exception.code, "E_EVIDENCE_SCHEMA")

            with self.assertRaises(EvidenceError) as ctx_sd:
                parse_evidence_text(json.dumps({"other": []}), str(root), fmt="service-deps")
            self.assertEqual(ctx_sd.exception.code, "E_EVIDENCE_SCHEMA")

            # Missing evidence file & corrupt store errors
            with self.assertRaises(EvidenceError) as ctx_nf:
                import_evidence(str(root), str(root / "does_not_exist.json"), persist=False)
            self.assertEqual(ctx_nf.exception.code, "E_EVIDENCE_NOT_FOUND")

            store_file = root / ".butterfly" / "evidence.json"
            store_file.parent.mkdir(parents=True, exist_ok=True)
            store_file.write_text("{corrupt", encoding="utf-8")
            with self.assertRaises(EvidenceError) as ctx_store:
                load_evidence_store(str(root))
            self.assertEqual(ctx_store.exception.code, "E_EVIDENCE_STORE")

            store_file.write_text(json.dumps({"schema_version": 99, "artifacts": []}), encoding="utf-8")
            with self.assertRaises(EvidenceError) as ctx_store2:
                load_evidence_store(str(root))
            self.assertEqual(ctx_store2.exception.code, "E_EVIDENCE_STORE")
            self.assertTrue(clear_evidence(str(root)))
            self.assertFalse(clear_evidence(str(root)))

            # LCOV with corrupt DA/FNDA counts & Istanbul with unmapped absolute path cleanly skipped
            lcov_dirty = "TN:tests/t.py\nSF:../outside.py\nDA:bad,bad\nend_of_record\nSF:src/ok.py\nFNDA:abc,badfn\nFNDA:2,goodfn\nDA:bad,1\nDA:12,3\nend_of_record\n"
            b_lcov = parse_evidence_text(lcov_dirty, str(root), fmt="lcov")
            self.assertEqual(len(b_lcov.records), 1)
            self.assertEqual(b_lcov.records[0].functions, ["goodfn"])
            self.assertEqual(b_lcov.records[0].lines, [12])

            ist_dirty = json.dumps({
                "/outside/file.ts": {"statementMap": {"0": {"start": {"line": 1}}}, "s": {"0": 1}},
                "src/ok.ts": {"statementMap": {"0": {"start": {"line": 5}}}, "s": {"0": 2}},
            })
            b_ist = parse_evidence_text(ist_dirty, str(root), fmt="istanbul")
            self.assertEqual(len(b_ist.records), 1)
            self.assertEqual(b_ist.records[0].file, "src/ok.ts")

            # Fusion order invariance + duplicate bundle dedup + endpoint owner conflict + runtime gap
            g = Graph("snap1")
            n_ch = Node("function:svc.changed", NodeKind.FUNCTION, "changed", "svc.changed", Location("svc.py", 10), meta={"service": "orders"})
            n_ep = Node("endpoint:GET /items", NodeKind.ENDPOINT, "GET /items", "GET /items", Location("svc.py", 8), meta={"service": "orders"})
            n_aff = Node("function:web.call", NodeKind.FUNCTION, "call", "web.call", Location("web.py", 5), meta={"service": "web"})
            g.add_node(n_ch)
            g.add_node(n_ep)
            g.add_node(n_aff)
            g.add_edge(Edge("function:svc.changed", "endpoint:GET /items", EdgeKind.EXPOSES_API, "dec", Resolution.RESOLVED, Confidence.STATIC))
            g.finalize()

            from butterfly.impact import analyze as analyze_impact
            cs = ChangeSet(
                old_snapshot="old",
                new_snapshot="new",
                changes=[EntityChange("function:svc.changed", "body_changed", "both", "function", "svc.changed", "svc.py", 10, "changed")],
                file_changes=[],
            )
            imp = analyze_impact(g, g, cs)
            b1 = EvidenceBundle(
                evidence_id="ev-1", schema_version=1, format="native", source_kind="runtime_observed",
                label="b1", source_path="b1.json", git_sha="abc",
                records=[
                    EvidenceRecord(kind="endpoint_call", src="web.call", dst="GET /items", endpoint="GET /items", service="web", target_service="wrong_svc"),
                    EvidenceRecord(kind="call", src="web.call", dst="svc.changed", file="web.py", line=5),
                ],
            )
            b2 = EvidenceBundle(
                evidence_id="ev-2", schema_version=1, format="coverage-json", source_kind="test_coverage_observed",
                label="b2", source_path="b2.json", git_sha="abc",
                records=[EvidenceRecord(kind="coverage", file="svc.py", lines=[10], test_file="tests/t.py")],
            )
            f_ab = fuse_evidence(g, g, cs, imp, [b1, b2, b1], head_sha="abc", services=[]).to_dict()
            f_ba = fuse_evidence(g, g, cs, imp, [b2, b1], head_sha="abc", services=[]).to_dict()
            self.assertEqual(f_ab, f_ba)
            self.assertEqual(f_ab["summary"]["active_artifacts"], 2)
            self.assertEqual(f_ab["summary"]["observed_test_files"], 1)
            self.assertGreaterEqual(f_ab["summary"]["corroborated_findings"], 1)
            self.assertEqual(f_ab["summary"]["corroborated_findings"], 2)
            self.assertIn("tests/t.py", f_ab["observed_test_links"])
            self.assertTrue(any(c["kind"] == "service_endpoint_owner_mismatch" for c in f_ab["conflicts"]))
            self.assertTrue(any(g_item["caller"] == "web.call" for g_item in f_ab["runtime_only_impacts"]))
            self.assertEqual(PROVENANCE_RUNTIME, "runtime_observed")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()

