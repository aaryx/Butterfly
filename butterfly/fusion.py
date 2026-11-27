"""Multi-source evidence fusion engine.

Fuses static graph consequences with contract bindings, declared architecture/service
manifests, and verified non-stale runtime or test-coverage evidence.

Invariants:
* Provenance classes remain strictly separated; runtime observation never alters
  static resolution confidence or turns ``INFERRED`` into statically ``CONFIRMED``.
* ``STALE``, ``UNVERIFIED``, and ``REJECTED`` evidence never enters authoritative
  findings, corroboration, or test selection.
* Static-vs-runtime disagreements produce explicit conflict records rather than
  silently overriding either source.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .evidence import (
    AUTHORITATIVE_COMPAT,
    COMPAT_REJECTED,
    COMPAT_STALE,
    EvidenceBundle,
    classify_bundle,
)
from .impact import Finding, ImpactReport
from .model import EdgeKind, Graph, Node, NodeKind
from .semdiff import ChangeSet
from .source import Snapshot
from .util import sanitize, stable_digest

PROVENANCE_STATIC = "static_resolved"
PROVENANCE_CONTRACT = "contract_derived"
PROVENANCE_DECLARED = "declared"
PROVENANCE_RUNTIME = "runtime_observed"
PROVENANCE_COVERAGE = "test_coverage_observed"
PROVENANCE_HISTORICAL = "historical_correlation"

_CONTRACT_EDGE_KINDS = frozenset({
    EdgeKind.EXPOSES_API,
    EdgeKind.CONSUMES_API,
    EdgeKind.PUBLISHES,
    EdgeKind.SUBSCRIBES,
    EdgeKind.READS,
    EdgeKind.WRITES,
    EdgeKind.CONFIGURES,
})
_CONTRACT_RULES = frozenset({"R7-SCHEMA-READERS", "R8-CONFIG-READERS", "R9-CONTRACT"})


@dataclass
class FusionReport:
    classifications: list[dict[str, Any]] = field(default_factory=list)
    active_ids: list[str] = field(default_factory=list)
    excluded_artifacts: list[dict[str, Any]] = field(default_factory=list)
    finding_provenance: dict[str, dict[str, Any]] = field(default_factory=dict)
    runtime_only_impacts: list[dict[str, Any]] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    observed_test_links: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    executed_files: dict[str, list[str]] = field(default_factory=dict)

    def summary(self) -> dict[str, Any]:
        corroborated = sum(
            1 for v in self.finding_provenance.values() if v.get("corroborated_by_runtime")
        )
        return {
            "active_artifacts": len(self.active_ids),
            "excluded_artifacts": len(self.excluded_artifacts),
            "corroborated_findings": corroborated,
            "runtime_only_impacts": len(self.runtime_only_impacts),
            "conflicts": len(self.conflicts),
            "observed_test_files": len(self.observed_test_links),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "summary": self.summary(),
            "artifacts": self.classifications,
            "excluded_artifacts": self.excluded_artifacts,
            "runtime_only_impacts": self.runtime_only_impacts,
            "conflicts": self.conflicts,
            "observed_test_links": {
                k: list(v) for k, v in sorted(self.observed_test_links.items())
            },
        }


def _static_base_provenance(finding: Finding) -> str:
    if finding.rule in _CONTRACT_RULES:
        return PROVENANCE_CONTRACT
    if finding.rule == "R10-WORKFLOW" or finding.affected.kind is NodeKind.WORKFLOW:
        return PROVENANCE_DECLARED
    for step in finding.path:
        if step.kind in _CONTRACT_EDGE_KINDS:
            return PROVENANCE_CONTRACT
    return PROVENANCE_STATIC


def _node_matches_name(node: Any, ref: str) -> bool:
    if not ref or node is None:
        return False
    qn = str(getattr(node, "qualname", "") or "")
    nm = str(getattr(node, "name", "") or (qn.rsplit(".", 1)[-1] if "." in qn else qn))
    if qn == ref or nm == ref:
        return True
    if "::" in qn and qn.split("::", 1)[1] == ref:
        return True
    if qn.endswith("." + ref):
        return True
    return False


def _static_callees(graph: Graph, src_node: Node) -> set[str]:
    targets: set[str] = set()
    for edge in graph.out_edges(src_node.id):
        if edge.kind not in (
            EdgeKind.CALLS,
            EdgeKind.CONSUMES_API,
            EdgeKind.EXPOSES_API,
        ):
            continue
        dst = graph.nodes.get(edge.dst)
        if dst is not None:
            targets.add(dst.qualname)
    return targets


def _find_node(graph: Graph, ref: str) -> Node | None:
    if not ref:
        return None
    for node in graph.nodes.values():
        if node.qualname == ref:
            return node
    matches = [n for n in graph.nodes.values() if _node_matches_name(n, ref)]
    if len(matches) == 1:
        return matches[0]
    return None


def fuse_evidence(
    old_graph: Graph,
    new_graph: Graph,
    change_set: ChangeSet,
    report: ImpactReport,
    bundles: list[EvidenceBundle],
    *,
    snapshot: Snapshot | None = None,
    head_sha: str | None = None,
    services: list[Any] | None = None,
) -> FusionReport:
    """Fuse non-stale runtime and coverage evidence into analysis results cleanly."""
    fusion = FusionReport()
    known_services = {getattr(s, "name", "") for s in (services or []) if getattr(s, "name", "")}
    for n in new_graph.nodes.values():
        if n.meta.get("service"):
            known_services.add(str(n.meta["service"]))

    active_bundles: list[tuple[EvidenceBundle, dict[str, Any]]] = []
    seen_bundle_ids: set[str] = set()
    ordered_bundles = sorted(
        bundles,
        key=lambda b: (b.evidence_id, b.git_sha, b.format, b.label, len(b.records)),
    )
    for bundle in ordered_bundles:
        if bundle.evidence_id in seen_bundle_ids:
            continue
        seen_bundle_ids.add(bundle.evidence_id)
        cls = classify_bundle(
            bundle,
            snapshot=snapshot,
            head_sha=head_sha,
            known_services=known_services,
        )
        cls["format"] = bundle.format
        cls["source_kind"] = bundle.source_kind
        cls["label"] = bundle.label
        cls["git_sha"] = bundle.git_sha
        cls["record_count"] = len(bundle.records)
        fusion.classifications.append(cls)
        if cls["compatibility"] in AUTHORITATIVE_COMPAT and cls["authoritative"]:
            fusion.active_ids.append(bundle.evidence_id)
            active_bundles.append((bundle, cls))
        else:
            fusion.excluded_artifacts.append({
                "evidence_id": bundle.evidence_id,
                "label": bundle.label,
                "compatibility": cls["compatibility"],
                "reasons": cls["reasons"],
                "note": (
                    "Excluded from authoritative fusion: snapshot mismatch or unverified telemetry"
                    if cls["compatibility"] in (COMPAT_STALE, COMPAT_REJECTED)
                    else "Excluded from authoritative fusion: could not bind to current snapshot"
                ),
            })

    # Fast indexes over active authoritative records
    covered_files: dict[str, set[str]] = {}
    covered_lines_by_file: dict[str, set[int]] = {}
    covered_funcs_by_file: dict[str, set[str]] = {}
    call_records: list[tuple[str, Any]] = []
    endpoint_records: list[tuple[str, Any]] = []
    changed_file_paths = {c.path for c in change_set.changes if c.path}
    changed_by_node_id = {c.node_id: c for c in change_set.changes}

    for bundle, _cls in active_bundles:
        ev_id = bundle.evidence_id
        for rec in bundle.records:
            if rec.kind == "coverage" and rec.file:
                covered_files.setdefault(rec.file, set()).add(ev_id)
                covered_lines_by_file.setdefault(rec.file, set()).update(rec.lines)
                covered_funcs_by_file.setdefault(rec.file, set()).update(rec.functions)
                if rec.test_file and rec.file in changed_file_paths:
                    links = fusion.observed_test_links.setdefault(rec.test_file, [])
                    entry = {
                        "file": rec.file,
                        "line_count": len(rec.lines),
                        "evidence_id": ev_id,
                    }
                    if entry not in links:
                        links.append(entry)
            elif rec.kind == "call":
                call_records.append((ev_id, rec))
            elif rec.kind in ("service_dep", "endpoint_call"):
                endpoint_records.append((ev_id, rec))

    for tf_key in fusion.observed_test_links:
        fusion.observed_test_links[tf_key].sort(key=lambda e: (e["file"], e["evidence_id"], e["line_count"]))
    fusion.executed_files = {k: sorted(v) for k, v in sorted(covered_files.items())}

    # 1. Enrich static findings without inflating static confidence
    for finding in report.findings:
        base_prov = _static_base_provenance(finding)
        sources: list[str] = [base_prov]
        evidence_ids: list[str] = []
        notes: list[str] = []

        aff = finding.affected
        loc = aff.location
        if loc and loc.path in covered_files:
            line_hit = not loc.line or (loc.line in covered_lines_by_file.get(loc.path, set()))
            func_hit = aff.name in covered_funcs_by_file.get(loc.path, set())
            if line_hit or func_hit or not covered_lines_by_file.get(loc.path):
                if PROVENANCE_COVERAGE not in sources:
                    sources.append(PROVENANCE_COVERAGE)
                evidence_ids.extend(sorted(covered_files[loc.path]))
                notes.append(f"Executed in coverage evidence at {loc.path}")

        for ev_id, rec in call_records:
            if (_node_matches_name(aff, rec.src) and _node_matches_name(finding.change, rec.dst)) or (
                _node_matches_name(finding.change, rec.src) and _node_matches_name(aff, rec.dst)
            ):
                if PROVENANCE_RUNTIME not in sources:
                    sources.append(PROVENANCE_RUNTIME)
                if ev_id not in evidence_ids:
                    evidence_ids.append(ev_id)
                notes.append(f"Call observed at runtime ({rec.src} -> {rec.dst})")

        ch_node_obj = new_graph.nodes.get(finding.change.node_id) or old_graph.nodes.get(finding.change.node_id)
        ch_svc = str(ch_node_obj.meta.get("service") or "") if ch_node_obj else ""
        for ev_id, rec in endpoint_records:
            ep_match = rec.endpoint and (
                _node_matches_name(finding.change, rec.endpoint)
                or _node_matches_name(aff, rec.endpoint)
            )
            svc_match = aff.meta.get("service") and rec.service == aff.meta.get("service")
            if ep_match or (svc_match and ch_svc and rec.target_service == ch_svc):
                if PROVENANCE_RUNTIME not in sources:
                    sources.append(PROVENANCE_RUNTIME)
                if ev_id not in evidence_ids:
                    evidence_ids.append(ev_id)
                notes.append(f"Service/endpoint runtime trace ({rec.src} -> {rec.dst})")

        corroborated = (
            PROVENANCE_RUNTIME in sources or PROVENANCE_COVERAGE in sources
        )
        dedup_notes = list(dict.fromkeys(notes))
        fusion.finding_provenance[finding.impact_id] = {
            "primary_provenance": base_prov,
            "provenances": sources,
            "corroborated_by_runtime": corroborated,
            "evidence_ids": sorted(set(evidence_ids)),
            "notes": dedup_notes[:5],
            "fusion_status": "corroborated" if corroborated else "static_only",
        }

    # 2. Identify static targets already reported per changed entity
    reported_pairs: set[tuple[str, str]] = {
        (f.affected.qualname, f.change.qualname) for f in report.findings
    }
    changed_nodes = [
        new_graph.nodes[cid] for cid in changed_by_node_id if cid in new_graph.nodes
    ] + [
        old_graph.nodes[cid]
        for cid in changed_by_node_id
        if cid not in new_graph.nodes and cid in old_graph.nodes
    ]

    # 3. Runtime-only uncovered impact gaps & static-vs-runtime conflicts
    seen_gaps: set[tuple[str, str]] = set()
    seen_conflicts: set[tuple[str, str, str]] = set()

    for ev_id, rec in call_records:
        for ch_node in changed_nodes:
            if _node_matches_name(ch_node, rec.dst):
                src_node = _find_node(new_graph, rec.src)
                src_qn = src_node.qualname if src_node else rec.src
                if (src_qn, ch_node.qualname) not in reported_pairs and (src_qn, ch_node.qualname) not in seen_gaps:
                    seen_gaps.add((src_qn, ch_node.qualname))
                    gap_id = "RT-GAP-" + stable_digest([ev_id, src_qn, ch_node.qualname])[:8]
                    fusion.runtime_only_impacts.append({
                        "gap_id": gap_id,
                        "provenance": PROVENANCE_RUNTIME,
                        "caller": src_qn,
                        "target": ch_node.qualname,
                        "evidence_id": ev_id,
                        "file": rec.file,
                        "line": rec.line,
                        "note": "Observed in runtime call evidence only; static graph lacked a direct caller edge",
                    })
        # Check for target conflict: runtime sees src -> dst, static resolves src calling different targets cleanly
        src_node = _find_node(new_graph, rec.src)
        dst_node = _find_node(new_graph, rec.dst)
        if src_node is not None:
            static_targets = _static_callees(new_graph, src_node)
            dst_qn = dst_node.qualname if dst_node else rec.dst
            if static_targets and dst_qn not in static_targets and not any(
                (_node_matches_name(dst_node, st) if dst_node is not None else st.endswith("." + rec.dst))
                for st in static_targets
            ):
                key = (src_node.qualname, dst_qn, ev_id)
                if key not in seen_conflicts:
                    seen_conflicts.add(key)
                    fusion.conflicts.append({
                        "conflict_id": "CONF-" + stable_digest(list(key))[:8],
                        "kind": "runtime_target_not_in_static_edges",
                        "source": src_node.qualname,
                        "static_evidence": {"targets": sorted(static_targets)[:10]},
                        "runtime_evidence": {
                            "target": sanitize(dst_qn, 160),
                            "evidence_id": ev_id,
                            "file": rec.file,
                            "line": rec.line,
                        },
                        "note": "Runtime call destination does not appear among static call edges for this caller",
                    })

    for ev_id, rec in endpoint_records:
        for ch_node in changed_nodes:
            ch_svc = str(ch_node.meta.get("service") or "")
            matches_ep = bool(rec.endpoint and _node_matches_name(ch_node, rec.endpoint))
            matches_svc = bool(ch_svc and rec.target_service == ch_svc)
            if matches_ep or matches_svc:
                pair = (rec.src, ch_node.qualname)
                if pair not in reported_pairs and pair not in seen_gaps:
                    seen_gaps.add(pair)
                    fusion.runtime_only_impacts.append({
                        "gap_id": "RT-GAP-" + stable_digest([ev_id, rec.src, ch_node.qualname])[:8],
                        "provenance": PROVENANCE_RUNTIME,
                        "caller": rec.src,
                        "target": ch_node.qualname,
                        "target_service": rec.target_service,
                        "endpoint": rec.endpoint,
                        "evidence_id": ev_id,
                        "note": "Observed via runtime service/endpoint telemetry; missing direct static consumer edge",
                    })

        # Conflict if runtime reports endpoint call from service A to endpoint E declared nowhere or on different service
        if rec.endpoint:
            matching_endpoints = [
                n for n in new_graph.nodes.values()
                if n.kind is NodeKind.ENDPOINT and _node_matches_name(n, rec.endpoint)
            ]
            if matching_endpoints and rec.target_service:
                declared_svcs = {
                    str(n.meta.get("service")) for n in matching_endpoints if n.meta.get("service")
                }
                if declared_svcs and rec.target_service not in declared_svcs:
                    key = (rec.src, rec.endpoint, ev_id)
                    if key not in seen_conflicts:
                        seen_conflicts.add(key)
                        fusion.conflicts.append({
                            "conflict_id": "CONF-" + stable_digest(list(key))[:8],
                            "kind": "service_endpoint_owner_mismatch",
                            "source": rec.src,
                            "endpoint": rec.endpoint,
                            "static_evidence": {"declared_services": sorted(declared_svcs)},
                            "runtime_evidence": {
                                "target_service": rec.target_service,
                                "evidence_id": ev_id,
                            },
                            "note": "Runtime service target differs from static OpenAPI/route owning service",
                        })

    fusion.runtime_only_impacts.sort(key=lambda r: (r["gap_id"], r["caller"], r["target"]))
    fusion.conflicts.sort(key=lambda r: (r["conflict_id"], r["source"]))
    return fusion

