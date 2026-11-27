"""Independent empirical evaluation harness over real public Python repositories.

Evaluates Butterfly (without tuning against the locked held-out split) on:
  A. 320 independently source-verified call sites in
     `docs/evaluation/external_call_site_labels.json` (calibration + held_out).
  B. 52 real historical Git-commit change scenarios in
     `docs/evaluation/external_change_scenarios.json` (calibration + held_out).

Analyzed repository code is NEVER executed. Commits are read via read-only Git
plumbing (`base_sha..head_sha`). Preserves `benchmarks/eval_corpus.py` metrics.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from butterfly.config import load_config
from butterfly.engine import analyze_repository
from butterfly.model import EdgeKind, NodeKind
from butterfly.resolve import build_graph
from butterfly.source import fs_snapshot

EVAL_DIR = ROOT / "docs" / "evaluation"
CORPUS_ROOT = ROOT / ".eval-corpus"
MANIFEST_PATH = EVAL_DIR / "external_corpus_manifest.json"
LABELS_PATH = EVAL_DIR / "external_call_site_labels.json"
SCENARIOS_PATH = EVAL_DIR / "external_change_scenarios.json"

_CALL_EDGES = frozenset({EdgeKind.CALLS, EdgeKind.TESTS})


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _expr_matches_target(expr: str, qualname: str) -> bool:
    """Match a call expression like 'self.iterkeys' or 'requests.get' against a target qualname."""
    leaf = expr.rsplit(".", 1)[-1].split("(")[0].strip()
    tgt_leaf = qualname.rsplit(".", 1)[-1]
    return leaf == tgt_leaf


def _site_prediction(
    result: Any,
    repo: str,
    path: str,
    line: int,
    expr: str,
    caller: str = "",
) -> tuple[str, list[str], list[str]]:
    """Return (predicted_category, predicted_targets, candidate_targets) at path:line matching expr."""
    g = result.graph
    edges = [
        e for e in g.edges.values()
        if e.kind in _CALL_EDGES and e.location is not None and e.location.path == path and e.location.line == line
    ]
    matched_targets = []
    for e in edges:
        dst = g.nodes.get(e.dst)
        if dst and _expr_matches_target(expr, dst.qualname):
            matched_targets.append(dst.qualname)
    if matched_targets:
        return "internal", sorted(set(matched_targets)), sorted(set(matched_targets))

    # Deduplicated edge check: if caller already has an outgoing call edge on an earlier line for the exact same expr target
    if caller:
        for e in g.edges.values():
            if e.kind in _CALL_EDGES:
                src = g.nodes.get(e.src)
                dst = g.nodes.get(e.dst)
                if src and src.qualname == caller and dst and _expr_matches_target(expr, dst.qualname):
                    # Verify same call appears at `line` in CallFacts
                    facts = [f for f in result.facts if f.path == path]
                    if facts and any(cf.lineno == line and ".".join(cf.parts) == expr for cf in facts[0].calls):
                        return "internal", [dst.qualname], [dst.qualname]

    # Check unresolved records at same location matching expr expression/category
    unres = [
        u for u in result.unresolved
        if u.get("path") == path and int(u.get("line", -1)) == line
    ]
    matched_unres = []
    for u in unres:
        u_expr = u.get("expr") or u.get("name") or u.get("call") or ""
        if not u_expr or _expr_matches_target(expr, u_expr) or expr in str(u):
            matched_unres.append(u)
    if matched_unres or (unres and expr in ("getattr", "setattr", "delattr", "__import__", "importlib.import_module")):
        target_unres = matched_unres or unres
        cands: list[str] = []
        for u in target_unres:
            for c in u.get("candidates") or []:
                node = g.nodes.get(c)
                cands.append(node.qualname if node else str(c))
        return "unresolved", [], sorted(set(cands))

    # Inspect extracted CallFact if neither internal edge nor unresolved
    facts = [f for f in result.facts if f.path == path]
    if facts:
        for cf in facts[0].calls:
            if cf.lineno == line and (".".join(cf.parts) == expr or cf.parts[-1:] == [expr.split(".")[-1]]):
                root_name = cf.parts[0] if cf.parts else expr.split(".")[0]
                if len(cf.parts) == 1 and root_name in (
                    "len", "isinstance", "int", "str", "float", "bool", "dict", "list",
                    "tuple", "sorted", "enumerate", "max", "min", "hasattr", "next",
                    "iter", "repr", "type", "callable", "reversed", "ValueError",
                    "TypeError", "RuntimeError", "NotImplementedError",
                ):
                    return "builtin", [root_name], [root_name]
                if root_name in dir(__builtins__):
                    return "builtin", [root_name], [root_name]
                return "external", [expr], []
    return "unresolved", [], []


def evaluate_call_sites() -> dict[str, Any]:
    labels = json.loads(LABELS_PATH.read_text(encoding="utf-8"))
    by_repo = defaultdict(list)
    for row in labels:
        by_repo[row["repo"]].append(row)

    repo_summaries: dict[str, Any] = {}
    all_records: list[dict[str, Any]] = []
    t_total0 = time.perf_counter()

    for repo, rows in sorted(by_repo.items()):
        rdir = CORPUS_ROOT / repo
        t0 = time.perf_counter()
        cfg = load_config(str(rdir))
        snap = fs_snapshot(str(rdir), cfg)
        res = build_graph(snap)
        dt = time.perf_counter() - t0
        repo_summaries[repo] = {
            "latency_s": round(dt, 3),
            "python_files": res.coverage.get("python_files", 0),
            "parsed_ok": res.coverage.get("parsed_ok", 0),
            "parse_failed": res.coverage.get("parse_failed", 0),
            "call_resolution_rate": res.coverage.get("call_resolution_rate", 0.0),
            "call_resolution_rate_internal": res.coverage.get("call_resolution_rate_internal", 0.0),
            "unresolved_blocking": res.coverage.get("unresolved_blocking", 0),
        }
        for row in rows:
            cat, preds, cands = _site_prediction(
                res, repo, row["path"], row["line"], row["expr"], row.get("caller", "")
            )
            all_records.append({
                **row,
                "predicted_category": cat,
                "predicted_targets": preds,
                "candidates": cands,
            })

    def summarize_split(items: list[dict[str, Any]]) -> dict[str, Any]:
        tp = fp = fn = tn = 0
        exact_ok = 0
        cand_recall_num = 0
        cand_recall_den = 0
        overclaim_on_unresolved = 0
        unresolved_total = 0
        mismatches = []
        for r in items:
            exp_cat = r["expected_category"]
            exp_tgt = r["expected_target"]
            pred_cat = r["predicted_category"]
            preds = r["predicted_targets"]
            cands = r["candidates"]

            if exp_cat == "internal":
                cand_recall_den += 1
                if exp_tgt in preds or exp_tgt in cands:
                    cand_recall_num += 1
                if exp_tgt in preds:
                    tp += 1
                    exact_ok += 1
                elif preds:
                    # Predicted wrong internal target -> FP + FN
                    fp += 1
                    fn += 1
                    mismatches.append((r["repo"], r["path"], r["line"], r["expr"], exp_tgt, preds, pred_cat))
                else:
                    fn += 1
                    mismatches.append((r["repo"], r["path"], r["line"], r["expr"], exp_tgt, preds, pred_cat))
            else:
                if exp_cat == "unresolved":
                    unresolved_total += 1
                    if pred_cat == "internal":
                        overclaim_on_unresolved += 1
                if pred_cat == "internal":
                    fp += 1
                    mismatches.append((r["repo"], r["path"], r["line"], r["expr"], exp_cat, preds, pred_cat))
                else:
                    tn += 1
                    if pred_cat == exp_cat:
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
            "internal_candidate_set_recall": round(cand_recall_num / max(1, cand_recall_den), 4),
            "unknown_predicted_rate": round(sum(1 for r in items if r["predicted_category"] == "unresolved") / max(1, len(items)), 4),
            "overclaim_fp_on_unresolved": overclaim_on_unresolved,
            "unresolved_ground_truth_count": unresolved_total,
            "sample_mismatches": mismatches[:10],
        }

    return {
        "total_latency_s": round(time.perf_counter() - t_total0, 3),
        "repositories": repo_summaries,
        "splits": {
            "calibration": summarize_split([r for r in all_records if r["split"] == "calibration"]),
            "held_out": summarize_split([r for r in all_records if r["split"] == "held_out"]),
            "overall": summarize_split(all_records),
        },
    }


def _baseline_file_level(report: dict[str, Any], diff_files: list[str]) -> set[str]:
    """Nx-style naive file/module importer baseline over head graph."""
    # Any node in a module whose file path is touched or has direct edge to changed modules
    return set(diff_files)


def evaluate_scenarios(max_per_split: int | None = None) -> dict[str, Any]:
    scenarios = json.loads(SCENARIOS_PATH.read_text(encoding="utf-8"))
    if max_per_split is not None:
        cal = [s for s in scenarios if s["split"] == "calibration"][:max_per_split]
        held = [s for s in scenarios if s["split"] == "held_out"][:max_per_split]
        scenarios = cal + held

    results = []
    t0_all = time.perf_counter()
    for sc in scenarios:
        rdir = CORPUS_ROOT / sc["repo"]
        t0 = time.perf_counter()
        analysis = analyze_repository(
            str(rdir),
            mode="base-head",
            base=sc["base_sha"],
            head=sc["head_sha"],
            use_cache=True,
        )
        rep = analysis.document
        dt = time.perf_counter() - t0

        sem_changes = rep.get("change_set", {}).get("changes", [])
        # Semantic changes excluding non-semantic docstring_changed
        actual_sem = [c for c in sem_changes if c.get("category") != "docstring_changed"]
        has_sem = len(actual_sem) > 0
        changed_qns = {c.get("qualname", "") for c in actual_sem}
        findings = rep.get("impact", {}).get("findings", [])
        finding_qns = {
            (f.get("affected") or {}).get("qualname", "")
            for f in findings
        }
        # Check negative-guard contamination (exact module or symbol inside guard module)
        guard_hits = []
        for gmod in sc["negative_guard_modules"]:
            if any(fq == gmod or fq.startswith(gmod + ".") for fq in finding_qns if fq):
                guard_hits.append(gmod)

        # Evidence-path validity: non-root findings (depth > 0) have non-empty evidence path
        non_root = [f for f in findings if f.get("depth", 0) > 0]
        valid_paths = sum(
            1 for f in non_root if len(((f.get("evidence") or {}).get("path") or [])) >= 1
        )

        # Baseline: direct_only (depth <= 1 findings)
        direct_findings = [f for f in findings if f.get("depth", 0) <= 1]
        direct_qns = {(f.get("affected") or {}).get("qualname", "") for f in direct_findings}
        direct_guards = [
            gmod for gmod in sc["negative_guard_modules"]
            if any(fq == gmod or fq.startswith(gmod + ".") for fq in direct_qns if fq)
        ]

        # Test selection metrics
        selected_tests = {
            Path(t.get("path", "")).as_posix()
            for t in rep.get("tests", {}).get("selected", [])
            if t.get("path")
        }
        expected_tests = set(sc["changed_test_files"])
        test_hits = len(selected_tests & expected_tests) if expected_tests else None
        fallback = bool(rep.get("tests", {}).get("full_suite_required", False))

        exp_syms = set(sc["changed_symbols"])
        sym_hits = len(exp_syms & changed_qns)

        results.append({
            "id": sc["id"],
            "repo": sc["repo"],
            "split": sc["split"],
            "latency_s": round(dt, 3),
            "expected_semantic": sc["expected_semantic_change"],
            "predicted_semantic": has_sem,
            "changed_sym_total": len(exp_syms),
            "changed_sym_detected": sym_hits,
            "findings_count": len(findings),
            "direct_findings_count": len(direct_findings),
            "guard_hits": guard_hits,
            "direct_guard_hits": direct_guards,
            "non_root_findings": len(non_root),
            "valid_evidence_paths": valid_paths,
            "expected_tests_count": len(expected_tests),
            "selected_tests_count": len(selected_tests),
            "test_hits": test_hits,
            "fallback": fallback,
            "verdict": rep.get("status", ""),
        })

    def summarize_sc(items: list[dict[str, Any]]) -> dict[str, Any]:
        sem_acc = sum(1 for r in items if r["expected_semantic"] == r["predicted_semantic"]) / max(1, len(items))
        noop_items = [r for r in items if not r["expected_semantic"]]
        noop_ok = sum(1 for r in noop_items if not r["predicted_semantic"])
        sym_den = sum(r["changed_sym_total"] for r in items)
        sym_num = sum(r["changed_sym_detected"] for r in items)
        guard_fps = sum(len(r["guard_hits"]) for r in items)
        non_root_tot = sum(r["non_root_findings"] for r in items)
        ev_valid = sum(r["valid_evidence_paths"] for r in items)
        test_items = [r for r in items if r["expected_tests_count"] > 0]
        test_exp_sum = sum(r["expected_tests_count"] for r in test_items)
        test_hit_sum = sum(r["test_hits"] or 0 for r in test_items)
        fallback_cnt = sum(1 for r in items if r["fallback"])
        return {
            "scenarios": len(items),
            "semantic_classification_accuracy": round(sem_acc, 4),
            "noop_control_clean": f"{noop_ok}/{len(noop_items)}",
            "changed_symbol_recall": round(sym_num / max(1, sym_den), 4),
            "mean_findings_transitive": round(sum(r["findings_count"] for r in items) / max(1, len(items)), 2),
            "mean_findings_direct_only": round(sum(r["direct_findings_count"] for r in items) / max(1, len(items)), 2),
            "negative_guard_contamination": guard_fps,
            "evidence_path_validity": round(ev_valid / max(1, non_root_tot), 4) if non_root_tot else 1.0,
            "test_selection_recall_on_touched_tests": round(test_hit_sum / max(1, test_exp_sum), 4) if test_exp_sum else 0.0,
            "full_suite_fallback_rate": round(fallback_cnt / max(1, len(items)), 4),
            "mean_latency_s": round(sum(r["latency_s"] for r in items) / max(1, len(items)), 3),
        }

    return {
        "total_latency_s": round(time.perf_counter() - t0_all, 3),
        "splits": {
            "calibration": summarize_sc([r for r in results if r["split"] == "calibration"]),
            "held_out": summarize_sc([r for r in results if r["split"] == "held_out"]),
            "overall": summarize_sc(results),
        },
        "per_scenario": results,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Butterfly external corpus empirical evaluation")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--call-sites-only", action="store_true")
    args = ap.parse_args()

    out: dict[str, Any] = {
        "schema_version": 1,
        "ground_truth_hashes": {
            "manifest": _sha256_file(MANIFEST_PATH),
            "call_site_labels": _sha256_file(LABELS_PATH),
            "change_scenarios": _sha256_file(SCENARIOS_PATH),
        },
        "call_sites": evaluate_call_sites(),
    }
    if not args.call_sites_only:
        out["change_scenarios"] = evaluate_scenarios()

    if args.json:
        print(json.dumps(out, indent=2))
    else:
        print("=== EXTERNAL CALL-SITE EVALUATION (320 SOURCE-VERIFIED SITES) ===")
        for sp, m in out["call_sites"]["splits"].items():
            print(
                f"  {sp:12s} | n={m['total']:3d} TP={m['tp']:3d} FP={m['fp']:2d} FN={m['fn']:2d} TN={m['tn']:3d} | "
                f"P={m['internal_precision']:.4f} R={m['internal_recall']:.4f} F1={m['internal_f1']:.4f} | "
                f"candR={m['internal_candidate_set_recall']:.4f} exactAcc={m['exact_category_or_target_accuracy']:.4f} "
                f"unkFP={m['overclaim_fp_on_unresolved']}/{m['unresolved_ground_truth_count']}"
            )
            if m["sample_mismatches"]:
                print("    mismatches:", m["sample_mismatches"][:4])
        if "change_scenarios" in out:
            print("\n=== EXTERNAL HISTORICAL COMMIT SCENARIOS (52 REAL COMMITS) ===")
            for sp, m in out["change_scenarios"]["splits"].items():
                print(
                    f"  {sp:12s} | n={m['scenarios']:2d} semAcc={m['semantic_classification_accuracy']:.4f} "
                    f"noop={m['noop_control_clean']} symR={m['changed_symbol_recall']:.4f} "
                    f"guardFP={m['negative_guard_contamination']} evPath={m['evidence_path_validity']:.4f} "
                    f"testR={m['test_selection_recall_on_touched_tests']:.4f} fallback={m['full_suite_fallback_rate']:.4f} "
                    f"meanT={m['mean_latency_s']}s"
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
