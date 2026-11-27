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


if __name__ == "__main__":  # pragma: no cover
    unittest.main()

