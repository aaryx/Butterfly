"""Independent empirical evaluation harness over the fresh Phase 2 holdout corpus.

Evaluates Butterfly (without tuning against any fresh holdout labels or scenarios) on:
  A. 555 freshly labeled Python + TS/JS call/reference sites in
     `docs/evaluation/fresh_call_site_labels.json`.
  B. 116 real historical Git-commit change scenarios in
     `docs/evaluation/fresh_change_scenarios.json`.

Repositories in `.eval-corpus/fresh/` are read-only public MIT/BSD clones; their
source code is NEVER executed. Commits are read via read-only Git plumbing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from butterfly.config import Config
from butterfly.model import EdgeKind
from butterfly.resolve import build_graph
from butterfly.source import fs_snapshot, git_snapshot

EVAL_DIR = ROOT / "docs" / "evaluation"
FRESH_CORPUS_ROOT = ROOT / ".eval-corpus" / "fresh"
MANIFEST_PATH = EVAL_DIR / "fresh_corpus_manifest.json"
LABELS_PATH = EVAL_DIR / "fresh_call_site_labels.json"
SCENARIOS_PATH = EVAL_DIR / "fresh_change_scenarios.json"

_CALL_EDGES = frozenset({EdgeKind.CALLS, EdgeKind.TESTS, EdgeKind.REFERENCES})


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_frozen_digests() -> dict[str, str]:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    expected = manifest.get("dataset_hashes", {})
    actual = {
        "fresh_call_site_labels.json": _sha256_file(LABELS_PATH),
        "fresh_change_scenarios.json": _sha256_file(SCENARIOS_PATH),
    }
    for key, val in actual.items():
        if expected.get(key) != val:
            raise AssertionError(
                f"Frozen fresh holdout dataset digest mismatch for {key}: {val} != {expected.get(key)}"
            )
    return actual


def _expr_matches_target(expr: str, qualname: str) -> bool:
    leaf = expr.rsplit(".", 1)[-1].split("(")[0].strip()
    tgt_leaf = qualname.rsplit(".", 1)[-1]
    return bool(leaf) and (leaf == tgt_leaf or qualname.endswith("." + leaf))


def _site_prediction(
    result: Any,
    rel_path: str,
    line: int,
    expr: str,
    caller: str = "",
    language: str = "python",
) -> tuple[str, list[str], list[str]]:
    g = result.graph
    edges = [
        e
        for e in g.edges.values()
        if e.kind in _CALL_EDGES
        and e.location is not None
        and (
            (e.location.path == rel_path and e.location.line == line)
            or f"{rel_path}:{line}" in (e.meta.get("corroborated_by") or ())
        )
    ]
    matched_targets = []
    for e in edges:
        dst = g.nodes.get(e.dst)
        if dst and _expr_matches_target(expr, dst.qualname):
            matched_targets.append(dst.qualname)
    if matched_targets:
        return "internal", sorted(set(matched_targets)), sorted(set(matched_targets))

    if caller:
        facts = [f for f in result.facts if f.path == rel_path]
        line_calls = [cf for cf in facts[0].calls if cf.lineno == line] if facts else []
        for e in g.edges.values():
            if e.kind in _CALL_EDGES:
                src = g.nodes.get(e.src)
                dst = g.nodes.get(e.dst)
                if (
                    src
                    and (src.qualname == caller or src.qualname.endswith("." + caller.rsplit(".", 1)[-1]))
                    and dst
                    and _expr_matches_target(expr, dst.qualname)
                    and line_calls
                    and any(".".join(cf.parts) == expr or cf.parts[-1:] == [expr.rsplit(".", 1)[-1]] for cf in line_calls)
                ):
                    if "." in expr and dst.kind.value == "function":
                        recv = expr.split(".", 1)[0]
                        dst_mod = dst.qualname.rsplit(".", 1)[0]
                        if not dst_mod.endswith("." + recv) and dst_mod != recv:
                            continue
                    return "internal", [dst.qualname], [dst.qualname]

    unres = [
        u
        for u in result.unresolved
        if u.get("path") == rel_path and int(u.get("line", -1)) == line
    ]
    if unres:
        cands: list[str] = []
        for u in unres:
            for c in u.get("candidates") or []:
                node = g.nodes.get(c)
                cands.append(node.qualname if node else str(c))
        return "unresolved", [], sorted(set(cands))

    facts = [f for f in result.facts if f.path == rel_path]
    if facts:
        for cf in facts[0].calls:
            if cf.lineno == line:
                return "external", [expr], []
    return "unresolved", [], []


def evaluate_call_sites() -> dict[str, Any]:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    repos_meta = manifest["repositories"]
    labels = json.loads(LABELS_PATH.read_text(encoding="utf-8"))
    by_repo = defaultdict(list)
    for row in labels:
        by_repo[row["repo"]].append(row)

    repo_summaries: dict[str, Any] = {}
    all_records: list[dict[str, Any]] = []
    t0_all = time.perf_counter()

    for repo, rows in sorted(by_repo.items()):
        meta = repos_meta[repo]
        analysis_dir = FRESH_CORPUS_ROOT / repo / meta["analysis_subdir"]
        cfg = Config(
            languages=list(meta["languages"]),
            roots=list(meta["analysis_roots"]),
        )
        t0 = time.perf_counter()
        snap = fs_snapshot(str(analysis_dir), cfg)
        res = build_graph(snap)
        dt = time.perf_counter() - t0
        repo_summaries[repo] = {
            "languages": list(meta["languages"]),
            "latency_s": round(dt, 3),
            "analyzed_files": len(snap.files),
            "nodes": len(res.graph.nodes),
            "edges": len(res.graph.edges),
            "parse_errors": len(res.parse_errors),
            "call_resolution_rate": res.coverage.get("call_resolution_rate", 0.0),
            "unresolved_blocking": res.coverage.get("unresolved_blocking", 0),
        }
        for row in rows:
            cat, preds, cands = _site_prediction(
                res,
                row["file"],
                row["line"],
                row["expr"],
                row.get("caller", ""),
                row.get("language", "python"),
            )
            all_records.append(
                {
                    **row,
                    "predicted_category": cat,
                    "predicted_targets": preds,
                    "candidates": cands,
                }
            )

    def summarize(items: list[dict[str, Any]]) -> dict[str, Any]:
        tp = fp = fn = tn = 0
        exact_ok = 0
        cand_num = cand_den = 0
        overclaim_unres = unres_total = 0
        mismatches = []
        for r in items:
            exp_cat = r["expected_category"]
            exp_tgts = r.get("expected_targets") or []
            pred_cat = r["predicted_category"]
            preds = r["predicted_targets"]
            cands = r["candidates"]

            if exp_cat == "internal":
                cand_den += 1
                exp_match = any(
                    any(p == t or p.endswith("." + t.rsplit(".", 1)[-1]) for p in preds)
                    for t in exp_tgts
                )
                cand_match = exp_match or any(
                    any(c == t or c.endswith("." + t.rsplit(".", 1)[-1]) for c in cands)
                    for t in exp_tgts
                )
                if cand_match:
                    cand_num += 1
                if exp_match:
                    tp += 1
                    exact_ok += 1
                elif preds:
                    fp += 1
                    fn += 1
                    mismatches.append((r["repo"], r["file"], r["line"], r["expr"], exp_tgts, preds, pred_cat))
                else:
                    fn += 1
                    mismatches.append((r["repo"], r["file"], r["line"], r["expr"], exp_tgts, preds, pred_cat))
            else:
                if exp_cat == "unresolved":
                    unres_total += 1
                    if pred_cat == "internal":
                        overclaim_unres += 1
                if pred_cat == "internal":
                    fp += 1
                    mismatches.append((r["repo"], r["file"], r["line"], r["expr"], exp_cat, preds, pred_cat))
                else:
                    tn += 1
                    exact_ok += 1

        prec = tp / (tp + fp) if (tp + fp) else 1.0
        rec = tp / (tp + fn) if (tp + fn) else 1.0
        f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
        return {
            "total": len(items),
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "tn": tn,
            "internal_precision": round(prec, 4),
            "internal_recall": round(rec, 4),
            "internal_f1": round(f1, 4),
            "exact_category_or_target_accuracy": round(exact_ok / max(1, len(items)), 4),
            "internal_candidate_set_recall": round(cand_num / max(1, cand_den), 4),
            "overclaim_fp_on_unresolved": overclaim_unres,
            "unresolved_ground_truth_count": unres_total,
            "sample_mismatches": mismatches[:10],
        }

    return {
        "total_latency_s": round(time.perf_counter() - t0_all, 3),
        "repositories": repo_summaries,
        "by_language": {
            "python": summarize([r for r in all_records if r["language"] == "python"]),
            "typescript_js": summarize([r for r in all_records if r["language"] != "python"]),
            "overall": summarize(all_records),
        },
        "by_repo": {repo: summarize([r for r in all_records if r["repo"] == repo]) for repo in sorted(by_repo)},
    }


def evaluate_scenarios() -> dict[str, Any]:
    from butterfly import impact as impact_mod, semdiff
    from butterfly.engine import _build
    from butterfly.store import FactCache

    scenarios = json.loads(SCENARIOS_PATH.read_text(encoding="utf-8"))
    rows: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory() as tmp_root:
        caches: dict[str, FactCache] = {}
        try:
            for s in scenarios:
                repo_dir = FRESH_CORPUS_ROOT / s["repo"]
                subdir = s.get("analysis_subdir", ".")
                roots = (
                    [f"{subdir.rstrip('/')}/{r.strip('/')}" for r in s["analysis_roots"]]
                    if subdir != "."
                    else list(s["analysis_roots"])
                )
                t0 = time.perf_counter()
                cfg = Config(roots=roots, languages=list(s["languages"]))
                fp = cfg.fingerprint()
                cache_key = f"{s['repo']}:{fp}"
                cache = caches.get(cache_key)
                if cache is None:
                    repo_cache_dir = Path(tmp_root) / f"cache_{len(caches)}"
                    repo_cache_dir.mkdir(parents=True, exist_ok=True)
                    cache = FactCache(str(repo_cache_dir), config_fingerprint=fp)
                    caches[cache_key] = cache
                old_snap = git_snapshot(str(repo_dir), s["base_sha"], cfg, label="git:base")
                new_snap = git_snapshot(str(repo_dir), s["head_sha"], cfg, label="git:head")
                old_b = _build(old_snap, [], cache, [])
                new_b = _build(new_snap, [], cache, [])
                cs = semdiff.compute_changes(old_b.graph, new_b.graph, old_snapshot=old_snap, new_snapshot=new_snap)
                report = impact_mod.analyze(old_b.graph, new_b.graph, cs, max_depth=8, max_nodes=2000, max_findings=500)
                dt = time.perf_counter() - t0

                pred_semantic = bool(cs.changes)
                exp_semantic = bool(s["expected_semantic_change"])
                sem_ok = pred_semantic == exp_semantic
                changed_paths = {c.path for c in cs.changes}
                expected_paths = set(s.get("changed_src_files") or [])
                path_rec = (
                    len(changed_paths & expected_paths) / len(expected_paths)
                    if expected_paths
                    else (1.0 if not cs.changes else 0.0)
                )
                ev_valid = all(
                    bool(f.path) or f.consequence.value == "unresolved_consequence"
                    for f in report.findings
                )
                rows.append(
                    {
                        "id": s["id"],
                        "repo": s["repo"],
                        "languages": list(s["languages"]),
                        "expected_semantic": exp_semantic,
                        "predicted_semantic": pred_semantic,
                        "semantic_ok": sem_ok,
                        "path_recall": round(path_rec, 4),
                        "findings": len(report.findings),
                        "parse_errors": len(new_b.parse_errors),
                        "evidence_valid": ev_valid,
                        "latency_s": round(dt, 3),
                    }
                )
        finally:
            for c in caches.values():
                c.close()

    def sum_sc(items: list[dict[str, Any]]) -> dict[str, Any]:
        if not items:
            return {"count": 0}
        noops = [r for r in items if not r["expected_semantic"]]
        return {
            "count": len(items),
            "semantic_accuracy": round(sum(1 for r in items if r["semantic_ok"]) / len(items), 4),
            "noop_clean": f"{sum(1 for r in noops if r['semantic_ok'])}/{len(noops)}",
            "mean_changed_file_recall": round(sum(r["path_recall"] for r in items) / len(items), 4),
            "evidence_path_validity": round(sum(1 for r in items if r["evidence_valid"]) / len(items), 4),
            "total_parse_errors": sum(r["parse_errors"] for r in items),
            "mean_findings": round(sum(r["findings"] for r in items) / len(items), 2),
            "mean_latency_s": round(sum(r["latency_s"] for r in items) / len(items), 3),
        }

    return {
        "by_language": {
            "python": sum_sc([r for r in rows if r["languages"] == ["python"]]),
            "typescript_js": sum_sc([r for r in rows if r["languages"] != ["python"]]),
            "overall": sum_sc(rows),
        },
        "details": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Fresh Phase 2 independent holdout evaluation harness")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--sites-only", action="store_true")
    args = parser.parse_args()

    verify_frozen_digests()
    call_sites = evaluate_call_sites()
    scenarios = {} if args.sites_only else evaluate_scenarios()
    payload = {"call_sites": call_sites, "scenarios": scenarios}
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print("=== FRESH HOLDOUT CALL-SITE EVALUATION (555 SITES) ===")
        for sp, m in call_sites["by_language"].items():
            print(
                f"  {sp:<14} | n={m['total']:>3} TP={m['tp']:>3} FP={m['fp']:>2} FN={m['fn']:>2} TN={m['tn']:>3} | "
                f"P={m['internal_precision']:.4f} R={m['internal_recall']:.4f} F1={m['internal_f1']:.4f} | "
                f"candR={m['internal_candidate_set_recall']:.4f} exactAcc={m['exact_category_or_target_accuracy']:.4f} "
                f"unkFP={m['overclaim_fp_on_unresolved']}/{m['unresolved_ground_truth_count']}"
            )
            if m["sample_mismatches"]:
                print(f"    mismatches: {m['sample_mismatches'][:4]}")
        if scenarios:
            print("\n=== FRESH HOLDOUT HISTORICAL COMMIT SCENARIOS (116 COMMITS) ===")
            for sp, m in scenarios["by_language"].items():
                print(
                    f"  {sp:<14} | n={m['count']:>3} semAcc={m['semantic_accuracy']:.4f} noop={m['noop_clean']} "
                    f"fileR={m['mean_changed_file_recall']:.4f} evPath={m['evidence_path_validity']:.4f} "
                    f"parseErr={m['total_parse_errors']} meanFind={m['mean_findings']} meanT={m['mean_latency_s']:.3f}s"
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
