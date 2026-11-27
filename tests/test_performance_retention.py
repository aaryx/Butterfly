"""Long-run memory stability and latency retention tests (Phase 9)."""

from __future__ import annotations

import gc
import json
import tempfile
import tracemalloc
import unittest
from pathlib import Path

from butterfly import engine
from butterfly.evidence import import_evidence
from butterfly.workspace import analyze_workspace
from tests.support import commit_all, run_git


class PerformanceRetentionTests(unittest.TestCase):
    def test_repeated_indexing_analysis_evidence_and_workspace_remain_memory_bounded(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "ws"
            ws.mkdir()
            repo = ws / "svc"
            repo.mkdir()
            run_git(repo, "init", "-q")
            run_git(repo, "config", "user.name", "Perf")
            run_git(repo, "config", "user.email", "perf@example.com")
            (repo / "mod.py").write_text(
                "def leaf(x: int) -> int:\n    return x + 1\n\ndef entry(v: int) -> int:\n    return leaf(v)\n",
                encoding="utf-8",
            )
            run_git(repo, "add", ".")
            commit_all(repo, "base")
            (repo / "mod.py").write_text(
                "def leaf(x: int, d: int = 1) -> int:\n    return x + d\n\ndef entry(v: int) -> int:\n    return leaf(v)\n",
                encoding="utf-8",
            )
            commit_all(repo, "v2")
            head_sha = run_git(repo, "rev-parse", "HEAD")

            ev = root / "ev.json"
            ev.write_text(
                json.dumps({"files": {"mod.py": {"executed_lines": [1, 2, 4, 5]}}, "meta": {"git_sha": head_sha}}),
                encoding="utf-8",
            )
            import_evidence(str(repo), str(ev), persist=True)
            (ws / ".butterfly-workspace.json").write_text(
                json.dumps({"schema_version": 1, "name": "ret-ws", "repositories": [{"id": "svc", "path": "svc"}]}),
                encoding="utf-8",
            )

            # Warmup once before baseline
            engine.index_repository(str(repo), use_cache=True)
            engine.analyze_repository(str(repo), mode="base-head", base="HEAD~1", head="HEAD", use_cache=True)
            res_ws = analyze_workspace(str(ws), mode="base-head", base="HEAD~1", head="HEAD", use_cache=True)
            res_ws.pop("_graph_new", None)
            gc.collect()

            tracemalloc.start()
            base_curr, _ = tracemalloc.get_traced_memory()
            for _ in range(8):
                engine.index_repository(str(repo), use_cache=True)
                engine.analyze_repository(str(repo), mode="base-head", base="HEAD~1", head="HEAD", use_cache=True)
                rw = analyze_workspace(str(ws), mode="base-head", base="HEAD~1", head="HEAD", use_cache=True)
                rw.pop("_graph_new", None)
            gc.collect()
            after_curr, peak_b = tracemalloc.get_traced_memory()
            tracemalloc.stop()

            growth_mb = (after_curr - base_curr) / (1024 * 1024)
            peak_mb = peak_b / (1024 * 1024)
            self.assertLess(growth_mb, 8.0, f"unbounded retained memory growth: {growth_mb:.2f} MB")
            self.assertLess(peak_mb, 64.0, f"unexpectedly high traced peak: {peak_mb:.2f} MB")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
