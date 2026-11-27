"""Isolated stdlib mutation testing harness for Butterfly (Phase 7).

Never modifies the main working tree: clones `butterfly/` into a temporary
directory, applies one mutation at a time, runs the relevant fast test module(s)
with `--failfast` and `PYTHONPATH=<temp_root>` under a subprocess timeout, and
restores the clean file before the next mutant.

Usage:
  python benchmarks/mutate.py
  python benchmarks/mutate.py --json
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Mutant:
    id: str
    module: str
    description: str
    target: str
    replacement: str
    tests: tuple[str, ...]
    occurrence: int = 1


MUTANTS: tuple[Mutant, ...] = (
    Mutant(
        "M01", "butterfly/resolve.py",
        "Treat `from . import sub` as top-level absolute import (`level >= 0`)",
        "if import_fact.module is None and import_fact.level == 0:",
        "if import_fact.module is None:",
        ("tests.test_resolution",),
    ),
    Mutant(
        "M02", "butterfly/resolve.py",
        "Misclassify missing first-party import as external dependency",
        'elif target_module.split(".")[0] in self._project_roots():',
        "elif False:",
        ("tests.test_resolution",),
    ),
    Mutant(
        "M03", "butterfly/resolve.py",
        "Leak nonlocal lookup to module-level definitions (`range(..., mod_len - 1, -1)`)",
        "for depth in range(len(parts), mod_len, -1):",
        "for depth in range(len(parts), max(-1, mod_len - 1), -1):",
        ("tests.test_resolution",),
    ),
    Mutant(
        "M04", "butterfly/resolve.py",
        "Silently collapse ambiguous self.attr receiver to first candidate instead of unresolved",
        'return Candidate(None, "unresolved", "ambiguous_receiver",\n                                 candidates=sorted(set(cands))[:8])',
        'return Candidate(sorted(set(cands))[0], "ok", "") if cands else Candidate(None, "unresolved", "local_binding")',
        ("tests.test_resolution",),
    ),
    Mutant(
        "M05", "butterfly/resolve.py",
        "Count dynamic API consumer URL as resolved in framework handler",
        'category="dynamic_api_consumer",',
        'category="dynamic_api_consumer", blocking=False, #',
        ("tests.test_resolution", "tests.test_scenarios"),
    ),
    Mutant(
        "M06", "butterfly/graph.py",
        "Ignore `edge_filter` in reverse_bfs (breaks containment non-propagation)",
        "if edge_filter is not None and not edge_filter(edge):\n                continue",
        "if False and edge_filter is not None:\n                continue",
        ("tests.test_graph_algorithms", "tests.test_impact"),
    ),
    Mutant(
        "M07", "butterfly/graph.py",
        "Traverse forward `out_edges` instead of reverse `in_edges` in reverse_bfs",
        "for edge in graph.in_edges(node_id):",
        "for edge in graph.out_edges(node_id):",
        ("tests.test_graph_algorithms",),
    ),
    Mutant(
        "M08", "butterfly/graph.py",
        "Off-by-one `max_depth` comparison (`depth > max_depth`)",
        "if depth >= max_depth:",
        "if depth > max_depth:",
        ("tests.test_graph_algorithms",),
    ),
    Mutant(
        "M09", "butterfly/graph.py",
        "Disable `max_nodes` truncation budget in BFS",
        "if len(seen) >= max_nodes + len(starts):",
        "if False:",
        ("tests.test_graph_algorithms",),
    ),
    Mutant(
        "M10", "butterfly/graph.py",
        "Return reversed edge path order in `shortest_path_edges`",
        "path.reverse()",
        "pass",
        ("tests.test_graph_algorithms", "tests.test_impact"),
    ),
    Mutant(
        "M11", "butterfly/semdiff.py",
        "Ignore `signature` changes in semantic diff comparison",
        '("signature", "signature_changed"),',
        "",
        ("tests.test_semdiff",),
    ),
    Mutant(
        "M12", "butterfly/semdiff.py",
        "Emit removed entities with `side=\"new\"` instead of `side=\"old\"`",
        'category="entity_removed",\n                side="old",',
        'category="entity_removed",\n                side="new",',
        ("tests.test_semdiff", "tests.test_impact"),
    ),
    Mutant(
        "M13", "butterfly/impact.py",
        "Promote inferred/declared edges to confirmed dependency instead of potential",
        "if any(edge.resolution in (Resolution.INFERRED, Resolution.DECLARED) for edge in path):",
        "if False:",
        ("tests.test_impact", "tests.test_resolution"),
    ),
    Mutant(
        "M14", "butterfly/impact.py",
        "Traverse all edges (including containment) during impact analysis",
        "edge_filter=lambda edge, allowed={k.value for k in kinds}: edge.kind.value in allowed,",
        "edge_filter=lambda edge, allowed=None: True,",
        ("tests.test_impact",),
    ),
    Mutant(
        "M15", "butterfly/impact.py",
        "Invert severity sort direction in `_prioritize`",
        "-SEVERITY_RANK.get(f.severity.value, 0),",
        "SEVERITY_RANK.get(f.severity.value, 0),",
        ("tests.test_impact",),
    ),
    Mutant(
        "M16", "butterfly/uncertainty.py",
        "Report analysis COMPLETE even when blocking limitations exist",
        'status = "PARTIAL" if any(item.severity == "blocking" for item in limitations) else "COMPLETE"',
        'status = "COMPLETE"',
        ("tests.test_uncertainty_scope", "tests.test_policy"),
    ),
    Mutant(
        "M17", "butterfly/uncertainty.py",
        "Mark unbounded dynamic constructs OUT_OF_SCOPE in change scope",
        'SCOPE_POTENTIALLY_RELEVANT, "unresolved", cat, upath,\n                    "SCOPE-UNBOUNDED-DYNAMIC",',
        'SCOPE_OUT_OF_SCOPE, "unresolved", cat, upath,\n                    "SCOPE-UNBOUNDED-DYNAMIC",',
        ("tests.test_uncertainty_scope",),
    ),
    Mutant(
        "M18", "butterfly/policy.py",
        "Allow incomplete analysis rule to pass without triggering",
        'if status != "COMPLETE":',
        "if False:",
        ("tests.test_policy", "tests.test_uncertainty_scope"),
    ),
    Mutant(
        "M19", "butterfly/store.py",
        "Drop `scope_bindings` when restoring cached FileFacts",
        'facts.scope_bindings = dict(data.get("scope_bindings") or {})',
        "facts.scope_bindings = {}",
        ("tests.test_store",),
    ),
    Mutant(
        "M20", "butterfly/contracts.py",
        "Fail to flag secret-like config keys in `is_secret_key`",
        "return bool(_SECRET_LIKE.search(key))",
        "return False",
        ("tests.test_contracts",),
    ),
    Mutant(
        "M21", "butterfly/behavior.py",
        "Disable `boundary_condition_changed` detection on loop/conditional bounds",
        'signals.append("boundary_condition_changed")',
        "pass",
        ("tests.test_behavioral_and_contracts",),
    ),
    Mutant(
        "M22", "butterfly/behavior.py",
        "Disable `auth_check_changed` detection on authorization predicates",
        'signals.append("auth_check_changed")',
        "pass",
        ("tests.test_behavioral_and_contracts",),
    ),
    Mutant(
        "M23", "butterfly/contracts.py",
        "Drop SQL `RENAME COLUMN` extraction",
        "_ALTER_RENAME_COL = re.compile(",
        '_ALTER_RENAME_COL = re.compile(r"(?!x)x" #',
        ("tests.test_behavioral_and_contracts",),
    ),
    Mutant(
        "M24", "butterfly/contracts.py",
        "Ignore OpenAPI response status code removal breaking change",
        '"response_status_removed", key,',
        '"response_status_ignored", key,',
        ("tests.test_behavioral_and_contracts",),
    ),
    Mutant(
        "M25", "butterfly/tsadapter.py",
        "Accept unsupported TypeScript major >= 7 compiler API",
        "if 4 <= major < 7:",
        "if major >= 4:",
        ("tests.test_typescript",),
    ),
    Mutant(
        "M26", "butterfly/services.py",
        "Disable service boundary lookup so cross-service endpoints collide",
        "return spec.name",
        'return ""',
        ("tests.test_cross_language",),
    ),
    Mutant(
        "M27", "butterfly/resolve.py",
        "Promote inferred cross-language `CONSUMES_API` edges to `RESOLVED`",
        "resolution=Resolution.INFERRED,\n            confidence=Confidence.HEURISTIC,",
        "resolution=Resolution.RESOLVED,\n            confidence=Confidence.STATIC,",
        ("tests.test_cross_language",),
    ),
    Mutant(
        "M28", "butterfly/impact.py",
        "Disable `R14-API-EXPOSURE-FLOW` cross-service API propagation rule",
        'rule="R14-API-EXPOSURE-FLOW",',
        'rule="R0-DISABLED",',
        ("tests.test_cross_language",),
    ),
    Mutant(
        "M29", "butterfly/impact.py",
        "Drop `failure_mode` classification in `_failure_mode_for_finding`",
        'if "auth_check_changed" in signals:\n        return (\n            "changed_authorization_behavior",',
        'if False:\n        return (\n            "changed_authorization_behavior",',
        ("tests.test_behavioral_and_contracts",),
    ),
    Mutant(
        "M30", "butterfly/util.py",
        "Skip secret redaction in `redact_secrets`",
        'scrubbed = _SECRET_ASSIGN_RE.sub(r"\\1\\2[REDACTED]\\2", scrubbed)',
        "scrubbed = scrubbed",
        ("tests.test_compare_slice", "tests.test_security"),
    ),
    Mutant(
        "M31", "butterfly/engine.py",
        "Suppress `smaller_not_safer_warning` when unresolved blocking increases",
        "if r_aff < l_aff and (r_unres_block > l_unres_block or r_block > l_block):",
        "if False:",
        ("tests.test_compare_slice",),
    ),
    Mutant(
        "M32", "butterfly/pyextract.py",
        "Drop `orelse` branch when extracting conditional `IfExp` assignment",
        "return _assignment_rhs_facts(expr.body) + _assignment_rhs_facts(expr.orelse)",
        "return _assignment_rhs_facts(expr.body)",
        ("tests.test_resolution",),
    ),
    Mutant(
        "M33", "butterfly/evidence.py",
        "Disable git_sha STALE detection on snapshot mismatch",
        "if not (b.startswith(a) or a.startswith(b)):",
        "if False:",
        ("tests.test_evidence_fusion",),
    ),
    Mutant(
        "M34", "butterfly/evidence.py",
        "Treat STALE compatibility as authoritative evidence",
        "AUTHORITATIVE_COMPAT = frozenset({COMPAT_MATCHED, COMPAT_PARTIAL})",
        "AUTHORITATIVE_COMPAT = frozenset({COMPAT_MATCHED, COMPAT_PARTIAL, COMPAT_STALE})",
        ("tests.test_evidence_fusion",),
    ),
    Mutant(
        "M35", "butterfly/evidence.py",
        "Bypass JSON max nesting depth guard in evidence ingestion",
        "if depth > max_depth:",
        "if False:",
        ("tests.test_evidence_fusion",),
    ),
    Mutant(
        "M36", "butterfly/evidence.py",
        "Skip secret redaction for evidence span attributes",
        "if _is_sensitive_attr_key(clean_key):",
        "if False:",
        ("tests.test_evidence_fusion",),
    ),
    Mutant(
        "M37", "butterfly/evidence.py",
        "Allow parent traversal (`..`) inside normalize_repo_path",
        "if not parts or any(p in (\".\", \"..\") for p in parts):",
        "if not parts:",
        ("tests.test_evidence_fusion",),
    ),
    Mutant(
        "M38", "butterfly/fusion.py",
        "Allow non-authoritative (STALE) evidence into active fusion",
        'if cls["compatibility"] in AUTHORITATIVE_COMPAT and cls["authoritative"]:',
        "if True:",
        ("tests.test_evidence_fusion",),
    ),
    Mutant(
        "M39", "butterfly/fusion.py",
        "Suppress runtime-only uncovered gap reporting",
        'fusion.runtime_only_impacts.append({',
        'if False: fusion.runtime_only_impacts.append({',
        ("tests.test_evidence_fusion",),
    ),
    Mutant(
        "M40", "butterfly/fusion.py",
        "Suppress static-vs-runtime target disagreement conflicts",
        "if static_targets and dst_qn not in static_targets and not any(",
        "if False and (",
        ("tests.test_evidence_fusion",),
    ),
    Mutant(
        "M41", "butterfly/workspace.py",
        "Allow manifest path argument escaping workspace root",
        'if not is_within(root_abs, candidate):\n            raise ConfigError("workspace manifest path escapes workspace root")',
        "if False:\n            pass",
        ("tests.test_workspace", "tests.test_coverage_branches"),
    ),
    Mutant(
        "M42", "butterfly/workspace.py",
        "Drop workspace namespace prefix (`repo_id::`), allowing cross-repo collisions",
        'ws_qn = f"{spec.repo_id}::{node.qualname}"',
        "ws_qn = node.qualname",
        ("tests.test_workspace",),
    ),
    Mutant(
        "M43", "butterfly/workspace.py",
        "Treat missing required workspace repository as COMPLETE instead of PARTIAL",
        'ws_status = "PARTIAL" if has_blocking else "COMPLETE"',
        'ws_status = "COMPLETE"',
        ("tests.test_workspace",),
    ),
    Mutant(
        "M44", "butterfly/workspace.py",
        "Disable cross-repo HTTP endpoint bridge edges",
        "if not candidates:\n            return",
        "return",
        ("tests.test_workspace",),
    ),
    Mutant(
        "M45", "butterfly/architecture.py",
        "Invert layer order check direction (`diff > 0` instead of `diff < 0`)",
        "bad = diff < 0 or (strict_adj and diff > 1)",
        "bad = False",
        ("tests.test_architecture_evolution",),
    ),
    Mutant(
        "M46", "butterfly/architecture.py",
        "Mark all architecture violations as pre-existing instead of baseline-diffing `new`",
        'entry["state"] = "new" if (old_graph is None or v["violation_id"] not in old_ids) else "existing"',
        'entry["state"] = "existing"',
        ("tests.test_architecture_evolution",),
    ),
    Mutant(
        "M47", "butterfly/architecture.py",
        "Disable `no_cycles` SCC cycle violation emission",
        'elif rule.rule_type == "no_cycles":',
        'elif rule.rule_type == "no_cycles" and False:',
        ("tests.test_architecture_evolution",),
    ),
    Mutant(
        "M48", "butterfly/architecture.py",
        "Disable `public_api_only` internal symbol protection",
        "if is_private and not same_file and _matches_selector(dst, rule.to_selector):",
        "if False:",
        ("tests.test_architecture_evolution",),
    ),
    Mutant(
        "M49", "butterfly/architecture.py",
        "Allow unknown architecture keys silently instead of raising ConfigError",
        "if unknown:\n        raise ConfigError(f\"unknown architecture keys: {', '.join(unknown)}\")",
        "if False:\n        pass",
        ("tests.test_architecture_evolution",),
    ),
    Mutant(
        "M50", "butterfly/evolution.py",
        "Mislabeled historical co-change correlation as causal static edge",
        '"provenance": "historical_correlation",',
        '"provenance": "static_resolved",',
        ("tests.test_architecture_evolution",),
    ),
    Mutant(
        "M51", "butterfly/evolution.py",
        "Count same-file edges as cross-module coupling",
        "if s_loc != d_loc:",
        "if True:",
        ("tests.test_architecture_evolution",),
    ),
    Mutant(
        "M52", "butterfly/config.py",
        "Allow empty `roots: []` in config validation (vacuous pass)",
        'if not isinstance(roots, list) or not roots or not all(isinstance(r, str) and r for r in roots):',
        'if not isinstance(roots, list) or not all(isinstance(r, str) and r for r in roots):',
        ("tests.test_coverage_branches", "tests.test_security"),
    ),
    Mutant(
        "M53", "butterfly/impact.py",
        "Promote module container severity back to HIGH on transitive touches",
        "if affected.kind in (NodeKind.MODULE, NodeKind.REPOSITORY) and change.category != \"entity_removed\":\n        return Severity.INFO",
        "if False:\n        return Severity.INFO",
        ("tests.test_impact",),
    ),
    Mutant(
        "M54", "butterfly/resolve.py",
        "Skip file-tree digest invalidation in TS FactCache",
        'ts_env_digest = short_hash(',
        'ts_env_digest = "static" #',
        ("tests.test_typescript",),
    ),
    Mutant(
        "M55", "butterfly/resolve.py",
        "Return stale cached TS facts without checking FactCache hit",
        "if cached is not None:",
        "if False:",
        ("tests.test_typescript",),
    ),
    Mutant(
        "M56", "butterfly/gitutil.py",
        "Allow leading dash in Git ref names (argument injection risk)",
        'if not candidate or candidate.startswith("-") or not _REF_RE.match(candidate):',
        'if not candidate or not _REF_RE.match(candidate):',
        ("tests.test_security",),
    ),
    Mutant(
        "M57", "butterfly/contracts.py",
        "Disable cycle protection (`seen_refs`) in recursive OpenAPI schema resolution",
        'if ref_str in seen_refs:\n            return {}, {}, {}',
        'if False:\n            return {}, {}, {}',
        ("tests.test_contracts", "tests.test_behavioral_and_contracts"),
    ),
    Mutant(
        "M58", "butterfly/services.py",
        "Collapse scoped endpoints across services by dropping `service::` prefix",
        'if service:\n        return f"{service}::{base}"',
        "if False:\n        pass",
        ("tests.test_polyglot_lab",),
    ),
    Mutant(
        "M59", "butterfly/policy.py",
        "Skip incomplete_analysis trigger when repository status is PARTIAL",
        'if status != "COMPLETE":\n                result.triggered = True',
        'if False:\n                result.triggered = True',
        ("tests.test_policy", "tests.test_uncertainty_scope", "tests.test_cli"),
    ),
    Mutant(
        "M60", "butterfly/policy.py",
        "Treat policy FAIL rules as PASS silently",
        'if any(r.verdict == "fail" for r in triggered):\n        verdict = "FAIL"',
        "if False:\n        verdict = 'FAIL'",
        ("tests.test_policy", "tests.test_cli"),
    ),
    Mutant(
        "M61", "butterfly/impact.py",
        "Skip `_event_flow_findings` forward propagation from publisher to subscriber",
        'if not pub_edges or max_depth < 2:',
        'if True:',
        ("tests.test_impact",),
    ),
    Mutant(
        "M62", "butterfly/impact.py",
        "Skip `_api_exposure_flow_findings` forward propagation across EXPOSES_API",
        'exp_edges = [e for e in graph.out_edges(handler_id) if e.kind is EdgeKind.EXPOSES_API]',
        'exp_edges = []',
        ("tests.test_workspace", "tests.test_cross_language"),
    ),
    Mutant(
        "M63", "butterfly/discovery.py",
        "Ignore root-anchored slash detection in gitignore patterns",
        'anchored = raw.startswith("/") or "/" in raw',
        'anchored = False',
        ("tests.test_discovery_git_engine",),
    ),
    Mutant(
        "M64", "butterfly/store.py",
        "Ignore adapter version mismatch when returning cached FileFacts",
        "if stored_hash != content_hash or adapter != ADAPTER_VERSION:",
        "if stored_hash != content_hash:",
        ("tests.test_store",),
    ),
    # Mission 5 Phase 7 expansion: evidence, fusion, workspace, architecture, evolution, policy, uncertainty, testimpact, contracts, cli, errors (M65..M106)
    Mutant(
        "M65", "butterfly/fusion.py",
        "Admit stale/unverified/rejected evidence bundles into authoritative fusion",
        'if cls["compatibility"] in AUTHORITATIVE_COMPAT and cls["authoritative"]:',
        "if True:",
        ("tests.test_evidence_fusion",),
    ),
    Mutant(
        "M66", "butterfly/fusion.py",
        "Ignore coverage evidence records during index building",
        'if rec.kind == "coverage" and rec.file:',
        "if False:",
        ("tests.test_evidence_fusion",),
    ),
    Mutant(
        "M67", "butterfly/fusion.py",
        "Drop observed_test_links recording for changed covered files",
        "if rec.test_file and rec.file in changed_file_paths:",
        "if False:",
        ("tests.test_evidence_fusion",),
    ),
    Mutant(
        "M68", "butterfly/fusion.py",
        "Suppress runtime-vs-static call destination conflict detection",
        "if static_targets and dst_qn not in static_targets and not any(",
        "if False and dst_qn not in static_targets and not any(",
        ("tests.test_evidence_fusion",),
    ),
    Mutant(
        "M69", "butterfly/fusion.py",
        "Suppress service endpoint owner mismatch conflict detection",
        "if declared_svcs and rec.target_service not in declared_svcs:",
        "if False:",
        ("tests.test_evidence_fusion",),
    ),
    Mutant(
        "M70", "butterfly/evidence.py",
        "Disable sensitive attribute redaction in telemetry ingestion",
        "if _is_sensitive_attr_key(clean_key):",
        "if False:",
        ("tests.test_evidence_fusion", "tests.test_security"),
    ),
    Mutant(
        "M71", "butterfly/evidence.py",
        "Allow '..' path traversal components in normalize_repo_path",
        'if not parts or any(p in (".", "..") for p in parts):',
        "if False:",
        ("tests.test_evidence_fusion", "tests.test_security"),
    ),
    Mutant(
        "M72", "butterfly/evidence.py",
        "Bypass unsupported evidence schema_version rejection in classify_bundle",
        "if bundle.schema_version != EVIDENCE_SCHEMA_VERSION:",
        "if False:",
        ("tests.test_evidence_fusion",),
    ),
    Mutant(
        "M73", "butterfly/evidence.py",
        "Bypass git_sha mismatch check when classifying bundle compatibility",
        "if not (b.startswith(a) or a.startswith(b)):",
        "if False:",
        ("tests.test_evidence_fusion",),
    ),
    Mutant(
        "M74", "butterfly/evidence.py",
        "Ignore file content hash mismatches when classifying bundle staleness",
        "if mismatched_files:",
        "if False:",
        ("tests.test_evidence_fusion", "tests.test_coverage_branches"),
    ),
    Mutant(
        "M75", "butterfly/evidence.py",
        "Disable MAX_EVIDENCE_FILE_BYTES size limit guard",
        "if raw_bytes > MAX_EVIDENCE_FILE_BYTES:",
        "if False:",
        ("tests.test_evidence_fusion",),
    ),
    Mutant(
        "M76", "butterfly/workspace.py",
        "Bypass path containment check on workspace repository paths",
        "if not is_within(root_abs, abs_repo) or not is_within(real_root, real_repo):",
        "if False:",
        ("tests.test_workspace",),
    ),
    Mutant(
        "M77", "butterfly/workspace.py",
        "Downgrade missing required workspace repo to warning/optional",
        "if spec.required:\n                missing_required += 1",
        "if False:\n                missing_required += 1",
        ("tests.test_workspace", "tests.test_distributed_lab"),
    ),
    Mutant(
        "M78", "butterfly/workspace.py",
        "Silently ignore ambiguous duplicate package owners across workspace repos",
        "if len(owners) > 1:",
        "if False:",
        ("tests.test_workspace",),
    ),
    Mutant(
        "M79", "butterfly/workspace.py",
        "Always mark workspace status COMPLETE even when blocking limitations exist",
        'has_blocking = any(item.get("severity") == "blocking" for item in limitations) or missing_required > 0',
        "has_blocking = False",
        ("tests.test_workspace", "tests.test_distributed_lab"),
    ),
    Mutant(
        "M80", "butterfly/workspace.py",
        "Accept unknown provider/consumer repository IDs in workspace contracts",
        "if provider not in seen_ids or consumer not in seen_ids:",
        "if False:",
        ("tests.test_workspace",),
    ),
    Mutant(
        "M81", "butterfly/architecture.py",
        "Disable strict_adjacent enforcement on layer_order rules",
        'strict_adj = bool(rule.params.get("strict_adjacent", False))',
        "strict_adj = False",
        ("tests.test_architecture_evolution",),
    ),
    Mutant(
        "M82", "butterfly/architecture.py",
        "Ignore forbid_dependency rule matches",
        "if _matches_selector(src, rule.from_selector) and _matches_selector(dst, rule.to_selector):",
        "if False:",
        ("tests.test_architecture_evolution",),
    ),
    Mutant(
        "M83", "butterfly/architecture.py",
        "Disable cross-service private coupling detection in service_isolation",
        "if s_svc and d_svc and s_svc != d_svc and dst.kind not in (",
        "if False and dst.kind not in (",
        ("tests.test_architecture_evolution",),
    ),
    Mutant(
        "M84", "butterfly/architecture.py",
        "Ignore public_api_only rule matches on private targets",
        "if is_private and not same_file and _matches_selector(dst, rule.to_selector):",
        "if False:",
        ("tests.test_architecture_evolution",),
    ),
    Mutant(
        "M85", "butterfly/architecture.py",
        "Skip no_cycles architecture rule checks",
        "for cyc in detect_cycles(graph):",
        "for cyc in []:",
        ("tests.test_architecture_evolution",),
    ),
    Mutant(
        "M86", "butterfly/architecture.py",
        "Return PASS verdict even when new error-severity architecture violations exist",
        '"verdict": "FAIL" if new_errors else "PASS",',
        '"verdict": "PASS",',
        ("tests.test_architecture_evolution",),
    ),
    Mutant(
        "M87", "butterfly/evolution.py",
        "Skip non-Git repository validation in analyze_evolution",
        'if not gitutil.is_repository(root):\n        raise GitError("not a Git repository", hint="initialize Git or pass --path <repo>")',
        "if False:\n        pass",
        ("tests.test_architecture_evolution", "tests.test_coverage_branches"),
    ),
    Mutant(
        "M88", "butterfly/evolution.py",
        "Mislabel historical co-change correlation provenance as static_resolved",
        '"provenance": "historical_correlation",\n            "note": "Historical co-change',
        '"provenance": "static_resolved",\n            "note": "Historical co-change',
        ("tests.test_architecture_evolution",),
    ),
    Mutant(
        "M89", "butterfly/policy.py",
        "Accept invalid unknown_handling mode in validate_policy",
        'if unknown_handling not in {"pass", "warn", "unknown", "fail"}:',
        "if False:",
        ("tests.test_policy", "tests.test_coverage_branches"),
    ),
    Mutant(
        "M90", "butterfly/policy.py",
        "Accept unsupported rule type in validate_policy",
        'if rule.get("type") not in ALLOWED_RULE_TYPES:',
        "if False:",
        ("tests.test_policy", "tests.test_coverage_branches"),
    ),
    Mutant(
        "M91", "butterfly/policy.py",
        "Accept invalid rule verdict in validate_policy",
        'if rule.get("verdict", "warn") not in ALLOWED_VERDICTS:',
        "if False:",
        ("tests.test_policy", "tests.test_coverage_branches"),
    ),
    Mutant(
        "M92", "butterfly/uncertainty.py",
        "Suppress PARSE_ERRORS blocking limitation when source files fail parsing",
        "if parse_errors:\n        limitations.append(",
        "if False:\n        limitations.append(",
        ("tests.test_uncertainty_scope", "tests.test_scenarios", "tests.test_discovery_git_engine"),
    ),
    Mutant(
        "M93", "butterfly/uncertainty.py",
        "Suppress UNRESOLVED_REFERENCES blocking limitation",
        "if blocking:\n        dynamic =",
        "if False:\n        dynamic =",
        ("tests.test_uncertainty_scope",),
    ),
    Mutant(
        "M94", "butterfly/uncertainty.py",
        "Suppress LOCAL_RECEIVER_CALLS informational limitation reporting",
        "if informational:\n        limitations.append(",
        "if False:\n        limitations.append(",
        ("tests.test_uncertainty_scope", "tests.test_resolution", "tests.test_scenarios"),
    ),
    Mutant(
        "M95", "butterfly/testimpact.py",
        "Do not force full test suite when shared config/manifest files change",
        "if any(path.endswith(pattern) or path == pattern for pattern in FULL_SUITE_PATTERNS):",
        "if False:",
        ("tests.test_impact", "tests.test_scenarios", "tests.test_distributed_lab"),
    ),
    Mutant(
        "M96", "butterfly/testimpact.py",
        "Do not force full test suite when blocking unresolved constructs exist",
        "if blocking:\n        selection.full_suite_required = True",
        "if False:\n        selection.full_suite_required = True",
        ("tests.test_impact", "tests.test_policy", "tests.test_scenarios", "tests.test_workspace"),
    ),
    Mutant(
        "M97", "butterfly/contracts.py",
        "Ignore non-nullable column additions in migration transition tracking",
        'if not nullable:\n                            breaking_transitions.append({',
        'if False:\n                            breaking_transitions.append({',
        ("tests.test_coverage_branches",),
    ),
    Mutant(
        "M98", "butterfly/contracts.py",
        "Ignore DROP column transitions in migration sequence tracking",
        'elif "DROP" in stmt.raw_head.upper():',
        "elif False:",
        ("tests.test_coverage_branches",),
    ),
    Mutant(
        "M99", "butterfly/contracts.py",
        "Skip dict validation on OpenAPI paths object",
        "if not isinstance(paths, dict):",
        "if False:",
        ("tests.test_contracts", "tests.test_coverage_branches"),
    ),
    Mutant(
        "M100", "butterfly/cli.py",
        "Allow lone --base without --head instead of raising UsageError",
        'if not (getattr(args, "base", None) and getattr(args, "head", None)):',
        "if False:",
        ("tests.test_cli", "tests.test_coverage_branches"),
    ),
    Mutant(
        "M101", "butterfly/cli.py",
        "Bypass --strict gate when analysis status is incomplete",
        'if strict and effective_status != "COMPLETE":',
        "if False:",
        ("tests.test_cli", "tests.test_policy"),
    ),
    Mutant(
        "M102", "butterfly/cli.py",
        "Ignore --strict-warn policy escalation exit code",
        'if verdict == "WARN" and getattr(args, "strict_warn", False):',
        "if False:",
        ("tests.test_developer_journeys", "tests.test_coverage_branches", "tests.test_cli", "tests.test_policy"),
    ),
    Mutant(
        "M103", "butterfly/cli.py",
        "Bypass --depth range bounds validation (1..64)",
        "if depth < 1 or depth > 64:",
        "if False:",
        ("tests.test_coverage_branches",),
    ),
    Mutant(
        "M104", "butterfly/cli.py",
        "Bypass --require-complete incomplete exit guard in cmd_analyze",
        'if args.require_complete and effective_status != "COMPLETE":',
        "if False:",
        ("tests.test_cli", "tests.test_coverage_branches"),
    ),
    Mutant(
        "M105", "butterfly/errors.py",
        "Omit actionable hint field from structured ButterflyError.to_dict()",
        'if self.hint:\n            payload["hint"] = self.hint',
        'if False:\n            payload["hint"] = self.hint',
        ("tests.test_coverage_branches",),
    ),
    Mutant(
        "M106", "butterfly/evidence.py",
        "Bypass explicit evidence format allow-list check",
        "if fmt not in VALID_EVIDENCE_FORMATS:",
        "if False:",
        ("tests.test_evidence_fusion",),
    ),
)


def _apply_mutant(src_text: str, mutant: Mutant) -> str:
    count = src_text.count(mutant.target)
    if count == 0:
        raise ValueError(f"{mutant.id}: target snippet not found in {mutant.module}")
    if mutant.occurrence == 1 and count == 1:
        return src_text.replace(mutant.target, mutant.replacement, 1)
    # Replace first occurrence deterministically
    idx = src_text.find(mutant.target)
    return src_text[:idx] + mutant.replacement + src_text[idx + len(mutant.target):]


def run_campaign(timeout_s: int = 45) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="butterfly-mutate-") as td:
        sandbox = Path(td)
        shutil.copytree(ROOT / "butterfly", sandbox / "butterfly", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "tests", sandbox / "tests", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "fixtures", sandbox / "fixtures", ignore=shutil.ignore_patterns("__pycache__", ".butterfly"))

        env = dict(os.environ, PYTHONPATH=str(sandbox))
        env.pop("PYTHONDONTWRITEBYTECODE", None)

        # Baseline sanity check inside sandbox
        base_proc = subprocess.run(
            [sys.executable, "-m", "unittest", "tests.test_graph_algorithms", "-q"],
            cwd=str(sandbox), env=env, capture_output=True, text=True, timeout=timeout_s,
        )
        if base_proc.returncode != 0:
            raise RuntimeError(f"Sandbox baseline failed: {base_proc.stderr}")

        for mutant in MUTANTS:
            target_file = sandbox / mutant.module
            original = target_file.read_text(encoding="utf-8")
            t0 = time.perf_counter()
            try:
                mutated = _apply_mutant(original, mutant)
                target_file.write_text(mutated, encoding="utf-8")
                proc = subprocess.run(
                    [sys.executable, "-m", "unittest", *mutant.tests, "--failfast", "-q"],
                    cwd=str(sandbox),
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                )
                elapsed = time.perf_counter() - t0
                if proc.returncode == 0:
                    status = "SURVIVED"
                else:
                    status = "KILLED"
                results.append({
                    "id": mutant.id,
                    "module": mutant.module,
                    "description": mutant.description,
                    "status": status,
                    "duration_s": round(elapsed, 2),
                    "tests": list(mutant.tests),
                })
            except subprocess.TimeoutExpired:
                elapsed = time.perf_counter() - t0
                results.append({
                    "id": mutant.id,
                    "module": mutant.module,
                    "description": mutant.description,
                    "status": "TIMEOUT",
                    "duration_s": round(elapsed, 2),
                    "tests": list(mutant.tests),
                })
            except Exception as exc:
                results.append({
                    "id": mutant.id,
                    "module": mutant.module,
                    "description": mutant.description,
                    "status": "ERROR",
                    "error": str(exc),
                    "duration_s": 0.0,
                    "tests": list(mutant.tests),
                })
            finally:
                target_file.write_text(original, encoding="utf-8")

    killed = sum(1 for r in results if r["status"] == "KILLED")
    survived = sum(1 for r in results if r["status"] == "SURVIVED")
    timeouts = sum(1 for r in results if r["status"] == "TIMEOUT")
    errors = sum(1 for r in results if r["status"] == "ERROR")
    score = killed / len(results) if results else 0.0
    return {
        "total": len(results),
        "killed": killed,
        "survived": survived,
        "timeout": timeouts,
        "error": errors,
        "mutation_score": round(score, 4),
        "results": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Butterfly Phase 7 isolated mutation testing runner")
    parser.add_argument("--json", action="store_true", help="Emit JSON summary")
    args = parser.parse_args()
    summary = run_campaign()
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(f"Mutation score: {summary['killed']}/{summary['total']} ({summary['mutation_score']*100:.1f}%) | survived={summary['survived']} timeout={summary['timeout']} error={summary['error']}")
        for r in summary["results"]:
            print(f"  {r['id']} | {r['status']:8s} | {r['duration_s']:5.2f}s | {r['module']:25s} | {r['description']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

