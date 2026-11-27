"""Consequence propagation.

Propagation rules are typed per change category: a body edit, a signature change
and a dropped database column do not use the same dependency kinds. Structural
containment edges are never traversed, so a local edit does not inflate into a
repository-wide impact.

Every finding carries the rule that produced it, the edge path that supports it,
its evidence grade and its limitations. Nothing is inferred from reachability
alone: a reached node is a *dependency*, and the finding says so explicitly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from . import ADAPTER_VERSION
from .graph import TraversalResult, shortest_path_edges
from .graph import reverse_bfs
from .model import (
    Confidence,
    ConsequenceKind,
    Edge,
    EdgeKind,
    Graph,
    Node,
    NodeKind,
    Resolution,
    Severity,
    SEVERITY_RANK,
)
from .semdiff import ChangeSet, EntityChange
from .util import stable_digest

#: category -> (snapshot side, rule id, traversed edge kinds in reverse)
RULES: dict[str, tuple[str, str, tuple[EdgeKind, ...]]] = {
    "entity_removed": (
        "old",
        "R1-REMOVED-REVERSE",
        (
            EdgeKind.CALLS,
            EdgeKind.REFERENCES,
            EdgeKind.IMPORTS,
            EdgeKind.INHERITS,
            EdgeKind.EXPOSES_API,
            EdgeKind.READS,
            EdgeKind.WRITES,
            EdgeKind.PUBLISHES,
            EdgeKind.SUBSCRIBES,
            EdgeKind.CONSUMES_API,
            EdgeKind.CONFIGURES,
            EdgeKind.TESTS,
            EdgeKind.DEPENDS_ON,
        ),
    ),
    "signature_changed": (
        "new",
        "R2-SIGNATURE-CALLERS",
        (EdgeKind.CALLS, EdgeKind.REFERENCES, EdgeKind.EXPOSES_API, EdgeKind.TESTS,
         EdgeKind.CONSUMES_API, EdgeKind.DEPENDS_ON),
    ),
    "decorators_changed": (
        "new",
        "R3-DECORATOR-SURFACE",
        (EdgeKind.CALLS, EdgeKind.REFERENCES, EdgeKind.EXPOSES_API, EdgeKind.TESTS,
         EdgeKind.DEPENDS_ON),
    ),
    "bases_changed": (
        "new",
        "R4-INHERITANCE",
        (EdgeKind.INHERITS, EdgeKind.CALLS, EdgeKind.TESTS, EdgeKind.DEPENDS_ON),
    ),
    "body_changed": (
        "new",
        "R5-BODY-LOCAL-DEPENDENTS",
        (EdgeKind.CALLS, EdgeKind.REFERENCES, EdgeKind.TESTS, EdgeKind.DEPENDS_ON),
    ),
    "value_changed": (
        "new",
        "R6-VALUE-REFERENCES",
        (EdgeKind.REFERENCES, EdgeKind.TESTS, EdgeKind.CONFIGURES, EdgeKind.DEPENDS_ON),
    ),
    "schema_object_removed": (
        "old",
        "R7-SCHEMA-READERS",
        (EdgeKind.READS, EdgeKind.WRITES, EdgeKind.REFERENCES, EdgeKind.DEFINES,
         EdgeKind.TESTS, EdgeKind.DEPENDS_ON),
    ),
    "config_declaration_removed": (
        "old",
        "R8-CONFIG-READERS",
        (EdgeKind.CONFIGURES, EdgeKind.TESTS, EdgeKind.DEPENDS_ON),
    ),
    "contract_changed": (
        "new",
        "R9-CONTRACT-CONSUMERS",
        (EdgeKind.CONSUMES_API, EdgeKind.EXPOSES_API, EdgeKind.SUBSCRIBES,
         EdgeKind.PUBLISHES, EdgeKind.TESTS, EdgeKind.DEPENDS_ON),
    ),
    "entity_added": ("new", "R10-ADDED-NO-DEPENDENTS", ()),
    "config_declaration_added": ("new", "R10-ADDED-NO-DEPENDENTS", ()),
    "schema_object_added": ("new", "R10-ADDED-NO-DEPENDENTS", ()),
    "edge_removed": ("new", "R11-EDGE-REMOVED", ()),
    "edge_added": ("new", "R12-EDGE-ADDED", ()),
}

CATEGORY_PRIORITY = [
    "signature_changed",
    "contract_changed",
    "schema_object_removed",
    "config_declaration_removed",
    "entity_removed",
    "decorators_changed",
    "bases_changed",
    "value_changed",
    "body_changed",
    "edge_removed",
    "entity_added",
    "schema_object_added",
    "config_declaration_added",
    "edge_added",
]

TEST_EDGE_KINDS = (EdgeKind.TESTS,)
_EVENT_FORWARD_CATEGORIES = frozenset(
    {
        "signature_changed",
        "body_changed",
        "contract_changed",
        "decorators_changed",
        "entity_removed",
        "edge_removed",
    }
)
_EVENT_DOWNSTREAM_EDGES = frozenset(
    {
        EdgeKind.CALLS,
        EdgeKind.REFERENCES,
        EdgeKind.EXPOSES_API,
        EdgeKind.CONSUMES_API,
        EdgeKind.TESTS,
        EdgeKind.DEPENDS_ON,
    }
)


def _append_downstream_bfs(
    out: list[Finding],
    graph: Graph,
    seed_id: str,
    base_path: list[Edge],
    base_depth: int,
    rule_id: str,
    primary: EntityChange,
    categories: list[str],
    remaining_depth: int,
    max_nodes: int,
    changes: ChangeSet,
) -> tuple[bool, list[str]]:
    if remaining_depth <= 0:
        return False, []
    rev = reverse_bfs(
        graph,
        [seed_id],
        edge_filter=lambda e: e.kind in _EVENT_DOWNSTREAM_EDGES,
        max_depth=remaining_depth,
        max_nodes=max_nodes,
    )
    reasons = list(rev.reasons[:2]) if rev.truncated else []
    for dep_id in rev.order:
        dep_node = graph.nodes.get(dep_id)
        if dep_node is None:
            continue
        tail_path = shortest_path_edges(graph, rev.parent_edge, seed_id, dep_id)
        if not tail_path:
            continue
        full_path = base_path + tail_path
        total_depth = base_depth + rev.depth.get(dep_id, len(tail_path))
        out.append(
            Finding(
                impact_id="",
                change=primary,
                affected=dep_node,
                depth=total_depth,
                rule=rule_id,
                consequence=_consequence_kind(primary, full_path, dep_node),
                severity=_severity(primary, dep_node, total_depth, categories),
                confidence=_confidence(full_path),
                path=full_path,
                categories=categories,
                limitations=_limitations(primary, full_path, dep_node, changes),
            )
        )
    return rev.truncated, reasons


def _event_flow_findings(
    graph: Graph,
    publisher_id: str,
    primary: EntityChange,
    categories: list[str],
    max_depth: int,
    max_nodes: int,
    changes: ChangeSet,
) -> tuple[list[Finding], bool, list[str]]:
    """Propagate 1 hop forward via PUBLISHES -> EVENT -> reverse SUBSCRIBES and downstream."""
    out: list[Finding] = []
    truncated = False
    reasons: list[str] = []
    pub_edges = [e for e in graph.out_edges(publisher_id) if e.kind is EdgeKind.PUBLISHES]
    if not pub_edges or max_depth < 2:
        return out, truncated, reasons
    remaining_depth = max(0, max_depth - 2)
    for pub_edge in pub_edges:
        event_id = pub_edge.dst
        sub_edges = [e for e in graph.in_edges(event_id) if e.kind is EdgeKind.SUBSCRIBES]
        for sub_edge in sub_edges:
            sub_id = sub_edge.src
            sub_node = graph.nodes.get(sub_id)
            if sub_node is None:
                continue
            base_path = [pub_edge, sub_edge]
            out.append(
                Finding(
                    impact_id="",
                    change=primary,
                    affected=sub_node,
                    depth=2,
                    rule="R13-EVENT-FLOW",
                    consequence=_consequence_kind(primary, base_path, sub_node),
                    severity=_severity(primary, sub_node, 2, categories),
                    confidence=_confidence(base_path),
                    path=base_path,
                    categories=categories,
                    limitations=_limitations(primary, base_path, sub_node, changes),
                )
            )
            trunc, r = _append_downstream_bfs(
                out, graph, sub_id, base_path, 2, "R13-EVENT-FLOW",
                primary, categories, remaining_depth, max_nodes, changes,
            )
            if trunc:
                truncated = True
                reasons.extend(r)
    return out, truncated, reasons


def _api_exposure_flow_findings(
    graph: Graph,
    seeds: list[tuple[str, list[Edge], int]],
    primary: EntityChange,
    categories: list[str],
    max_depth: int,
    max_nodes: int,
    changes: ChangeSet,
) -> tuple[list[Finding], bool, list[str]]:
    """Propagate 1 hop forward via EXPOSES_API -> ENDPOINT -> reverse CONSUMES_API & callers."""
    out: list[Finding] = []
    truncated = False
    reasons: list[str] = []
    for handler_id, prefix_path, prefix_depth in seeds:
        if prefix_depth >= max_depth:
            continue
        exp_edges = [e for e in graph.out_edges(handler_id) if e.kind is EdgeKind.EXPOSES_API]
        for exp_edge in exp_edges:
            ep_id = exp_edge.dst
            ep_node = graph.nodes.get(ep_id)
            if ep_node is None:
                continue
            ep_path = prefix_path + [exp_edge]
            ep_depth = prefix_depth + 1
            out.append(
                Finding(
                    impact_id="",
                    change=primary,
                    affected=ep_node,
                    depth=ep_depth,
                    rule="R14-API-EXPOSURE-FLOW",
                    consequence=_consequence_kind(primary, ep_path, ep_node),
                    severity=_severity(primary, ep_node, ep_depth, categories),
                    confidence=_confidence(ep_path),
                    path=ep_path,
                    categories=categories,
                    limitations=_limitations(primary, ep_path, ep_node, changes),
                )
            )
            remaining = max(0, max_depth - ep_depth)
            trunc, r = _append_downstream_bfs(
                out, graph, ep_id, ep_path, ep_depth, "R14-API-EXPOSURE-FLOW",
                primary, categories, remaining, max_nodes, changes,
            )
            if trunc:
                truncated = True
                reasons.extend(r)
    return out, truncated, reasons


@dataclass
class Finding:
    impact_id: str
    change: EntityChange
    affected: Node
    depth: int
    rule: str
    consequence: ConsequenceKind
    severity: Severity
    confidence: Confidence
    path: list[Edge]
    categories: list[str]
    limitations: list[str] = field(default_factory=list)

    def to_dict(self, snapshots: dict[str, str] | None = None) -> dict[str, Any]:
        failure_mode, failure_note = _failure_mode_for_finding(self.change, self.path)
        return {
            "impact_id": self.impact_id,
            "rule": self.rule,
            "consequence": self.consequence.value,
            "severity": self.severity.value,
            "confidence": self.confidence.value,
            "depth": self.depth,
            "failure_mode": failure_mode,
            "failure_note": failure_note,
            "change": {
                "change_ids": [c.change_id for c in [self.change]],
                "node_id": self.change.node_id,
                "category": self.change.category,
                "categories": list(self.categories),
                "side": self.change.side,
                "qualname": self.change.qualname,
                "location": {"path": self.change.path, "line": self.change.line},
                "detail": self.change.detail,
                "potentially_breaking": self.change.breaking_hint,
                "behavioral_signals": list(self.change.behavioral_signals),
                "boundary_suggestions": list(self.change.boundary_suggestions),
            },
            "affected": {
                "node_id": self.affected.id,
                "kind": self.affected.kind.value,
                "qualname": self.affected.qualname,
                "location": self.affected.location.to_dict() if self.affected.location else None,
            },
            "evidence": {
                "path": [
                    {
                        "edge": edge.kind.value,
                        "resolution": edge.resolution.value,
                        "confidence": edge.confidence.value,
                        "method": edge.method,
                        "from": edge.src,
                        "to": edge.dst,
                        "location": edge.location.to_dict() if edge.location else None,
                    }
                    for edge in self.path
                ],
                "snapshots": snapshots or {},
                "adapter_version": ADAPTER_VERSION,
                "limitations": list(self.limitations),
            },
        }


@dataclass
class ImpactReport:
    findings: list[Finding]
    summary: dict[str, Any]
    truncated: bool = False
    truncation_reasons: list[str] = field(default_factory=list)
    skipped_categories: dict[str, int] = field(default_factory=dict)

    def tests(self) -> list[Finding]:
        return [f for f in self.findings if f.affected.kind is NodeKind.TEST]

    def non_test(self) -> list[Finding]:
        return [f for f in self.findings if f.affected.kind is not NodeKind.TEST]


def analyze(
    old_graph: Graph,
    new_graph: Graph,
    changes: ChangeSet,
    *,
    max_depth: int = 8,
    max_nodes: int = 2000,
    max_findings: int = 500,
) -> ImpactReport:
    """Propagate every change through the graph that can still see the old state."""
    findings: list[Finding] = []
    truncated = False
    reasons: list[str] = []
    skipped: dict[str, int] = {}

    grouped = changes.by_node()
    for node_id in sorted(grouped):
        node_changes = grouped[node_id]
        categories = sorted({c.category for c in node_changes})
        primary = _primary(node_changes)
        side, rule_id, kinds = RULES.get(primary.category, ("new", "R0-UNKNOWN", ()))
        if not kinds:
            skipped[primary.category] = skipped.get(primary.category, 0) + 1
            continue
        graph = old_graph if side == "old" else new_graph
        if node_id not in graph.nodes:
            skipped[primary.category] = skipped.get(primary.category, 0) + 1
            continue
        traversal = reverse_bfs(
            graph,
            [node_id],
            edge_filter=lambda edge, allowed={k.value for k in kinds}: edge.kind.value in allowed,
            max_depth=max(1, min(max_depth, _category_depth(primary.category))),
            max_nodes=max_nodes,
        )
        if traversal.truncated:
            truncated = True
            reasons.extend(traversal.reasons[:2])
        for affected_id in traversal.order:
            affected = graph.nodes.get(affected_id)
            if affected is None:
                continue
            path = shortest_path_edges(graph, traversal.parent_edge, node_id, affected_id)
            if not path:
                continue
            merged_limitations = _limitations(primary, path, affected, changes)
            findings.append(
                Finding(
                    impact_id="",
                    change=primary,
                    affected=affected,
                    depth=traversal.depth.get(affected_id, 0),
                    rule=rule_id,
                    consequence=_consequence_kind(primary, path, affected),
                    severity=_severity(primary, affected, traversal.depth.get(affected_id, 0),
                                       categories),
                    confidence=_confidence(path),
                    path=path,
                    categories=categories,
                    limitations=merged_limitations,
                )
            )
        if primary.category in _EVENT_FORWARD_CATEGORIES:
            ev_findings, ev_trunc, ev_reasons = _event_flow_findings(
                graph, node_id, primary, categories, max_depth, max_nodes, changes
            )
            findings.extend(ev_findings)
            if ev_trunc:
                truncated = True
                reasons.extend(ev_reasons)
            api_seeds: list[tuple[str, list[Edge], int]] = [(node_id, [], 0)]
            if primary.category != "body_changed":
                for affected_id in traversal.order:
                    p = shortest_path_edges(graph, traversal.parent_edge, node_id, affected_id)
                    if p:
                        api_seeds.append((affected_id, p, traversal.depth.get(affected_id, len(p))))
            api_findings, api_trunc, api_reasons = _api_exposure_flow_findings(
                graph, api_seeds, primary, categories, max_depth, max_nodes, changes
            )
            findings.extend(api_findings)
            if api_trunc:
                truncated = True
                reasons.extend(api_reasons)

    findings = _deduplicate(findings)
    findings = _prioritize(findings)
    if len(findings) > max_findings:
        truncated = True
        reasons.append(f"finding limit {max_findings} reached")
        findings = findings[:max_findings]
    for index, finding in enumerate(findings, start=1):
        finding.impact_id = f"IMPACT-{index:04d}"

    summary = _summary(findings, changes, truncated)
    return ImpactReport(findings=findings, summary=summary, truncated=truncated,
                        truncation_reasons=sorted(set(reasons)),
                        skipped_categories=skipped)


def _category_depth(category: str) -> int:
    """Per-category depth ceilings: schema/config reach is naturally deeper."""
    return {
        "schema_object_removed": 12,
        "config_declaration_removed": 6,
        "contract_changed": 6,
        "body_changed": 4,
        "value_changed": 4,
    }.get(category, 8)


def _primary(changes: list[EntityChange]) -> EntityChange:
    ordered = sorted(
        changes,
        key=lambda c: (CATEGORY_PRIORITY.index(c.category)
                       if c.category in CATEGORY_PRIORITY else len(CATEGORY_PRIORITY),
                       c.change_id),
    )
    return ordered[0]


def _consequence_kind(change: EntityChange, path: list[Edge], affected: Node) -> ConsequenceKind:
    if affected.kind is NodeKind.TEST:
        return ConsequenceKind.CONFIRMED_DEPENDENCY
    if any(edge.resolution in (Resolution.INFERRED, Resolution.DECLARED) for edge in path):
        return ConsequenceKind.POTENTIAL
    if any(edge.kind in (EdgeKind.CONSUMES_API, EdgeKind.EXPOSES_API, EdgeKind.PUBLISHES, EdgeKind.SUBSCRIBES)
           for edge in path):
        return ConsequenceKind.POTENTIAL
    if change.category in ("schema_object_removed", "config_declaration_removed",
                           "contract_changed"):
        return ConsequenceKind.POTENTIAL
    return ConsequenceKind.CONFIRMED_DEPENDENCY


def _failure_mode_for_finding(change: EntityChange, path: list[Edge]) -> tuple[str, str]:
    """Map semantic/behavioral change category to a domain failure mode without overclaiming."""
    cat = change.category
    signals = set(change.behavioral_signals)
    if cat == "entity_removed":
        return (
            "missing_symbol",
            "removed entity leaves static references dangling unless updated or guarded",
        )
    if cat == "signature_changed":
        return (
            "incompatible_invocation",
            "callers may pass mismatched arguments or omit newly required parameters",
        )
    if cat == "schema_object_removed":
        return (
            "schema_breakage",
            "queries referencing removed schema object may fail against updated migrations",
        )
    if cat == "config_declaration_removed":
        return (
            "config_key_removed",
            "configuration readers may see missing or fallback defaults at runtime",
        )
    if cat == "contract_changed":
        detail = (change.detail or "").lower()
        if "response_field_removed" in detail or "response_status_removed" in detail:
            return (
                "missing_response_field",
                "API consumers expecting removed response fields or status codes may break",
            )
        if "required_request_field_added" in detail or "parameter_breaking_change" in detail:
            return (
                "missing_required_request_field",
                "API consumers not supplying newly required inputs may receive validation errors",
            )
        if "authentication_requirement_changed" in detail:
            return (
                "auth_requirement_drift",
                "endpoint security requirement changed; callers may fail authorization",
            )
        return (
            "contract_incompatibility",
            "API contract constraints changed; consumers may observe incompatible payloads",
        )
    if cat == "decorators_changed":
        return (
            "routing_or_wrapper_drift",
            "changed decorator may alter routing, permissions, caching, or handler wrapping",
        )
    if cat == "bases_changed":
        return (
            "inheritance_contract_drift",
            "subclass and caller method dispatch expectations may shift",
        )
    if any(edge.kind in (EdgeKind.PUBLISHES, EdgeKind.SUBSCRIBES) for edge in path):
        return (
            "broken_event_contract",
            "event subscribers may receive altered payloads or stop receiving published topics",
        )
    if "auth_check_changed" in signals:
        return (
            "changed_authorization_behavior",
            "authorization guard behavior changed; dependent flows should re-verify access rules",
        )
    if "boundary_condition_changed" in signals:
        return (
            "changed_boundary_behavior",
            "dependent may observe altered comparison threshold behavior; runtime breakage is not proven",
        )
    if "exception_behavior_changed" in signals:
        return (
            "changed_exception_behavior",
            "exception raised or handled changed; callers may encounter different error paths",
        )
    if "return_contract_changed" in signals:
        return (
            "changed_return_contract",
            "return value structure or None-handling changed; callers may observe unexpected values",
        )
    if "side_effect_changed" in signals:
        return (
            "changed_side_effect_behavior",
            "external I/O, event emission, or database side effects altered",
        )
    return (
        "changed_callee_behavior",
        "dependent relies on changed entity behavior; runtime breakage is not proven statically",
    )


def _confidence(path: list[Edge]) -> Confidence:
    grades = [edge.confidence for edge in path]
    for grade in (Confidence.UNRESOLVED, Confidence.HEURISTIC, Confidence.DECLARED,
                  Confidence.STATIC, Confidence.OBSERVED):
        if grade in grades:
            return grade
    return Confidence.STATIC


def _severity(change: EntityChange, affected: Node, depth: int,
              categories: list[str]) -> Severity:
    """Documented severity rubric (see docs/POLICY_RULES.md).

    Severity is *potential impact*, never confidence. A high-severity finding may
    be low-confidence and is always labelled as such.
    """
    if affected.kind is NodeKind.TEST:
        return Severity.INFO
    if affected.kind in (NodeKind.MODULE, NodeKind.REPOSITORY) and change.category != "entity_removed":
        return Severity.INFO
    critical_categories = {
        "signature_changed",
        "contract_changed",
        "schema_object_removed",
        "config_declaration_removed",
    }
    if any(category in critical_categories for category in categories):
        return Severity.HIGH if depth <= 3 else Severity.MEDIUM
    if change.category == "entity_removed":
        public = bool((change.node_kind in ("function", "method", "class", "endpoint", "table",
                                            "column"))
                      and not change.qualname.split(".")[-1].startswith("_"))
        return Severity.HIGH if public else Severity.MEDIUM
    if affected.kind is NodeKind.WORKFLOW:
        criticality = str((affected.meta or {}).get("criticality", "normal"))
        return Severity.HIGH if criticality in ("high", "critical") else Severity.MEDIUM
    if change.category in ("body_changed", "value_changed", "edge_removed"):
        return Severity.MEDIUM if depth <= 1 else Severity.LOW
    return Severity.LOW


def _limitations(change: EntityChange, path: list[Edge], affected: Node,
                 changes: ChangeSet) -> list[str]:
    notes: list[str] = []
    if change.category in ("schema_object_removed", "config_declaration_removed"):
        notes.append("Reachability shows reliance on the removed declaration; it does not "
                     "prove a runtime failure.")
    if change.category == "body_changed":
        notes.append("A body change does not change the interface; dependents are listed for "
                     "review, not as predictors of breakage.")
    if change.possibly_renamed_from:
        notes.append("Identity may have changed (possible rename); dependents of the old name "
                     "are reported from the previous snapshot.")
    for edge in path:
        if edge.resolution.value == "inferred":
            notes.append(f"Edge {edge.kind.value} is inferred ({edge.note or 'heuristic'}).")
        elif edge.confidence is Confidence.HEURISTIC:
            notes.append(f"Edge {edge.kind.value} is heuristic.")
    if changes.truncated:
        notes.append("The change set was truncated; consequences of omitted changes are unknown.")
    if affected.meta.get("declared"):
        notes.append("Affected entity is a declared workflow member, not a code entity.")
    return sorted(set(notes))


def _deduplicate(findings: list[Finding]) -> list[Finding]:
    """One finding per (affected entity, changed entity), shortest path kept."""
    best: dict[tuple[str, str], Finding] = {}
    for finding in findings:
        key = (finding.affected.id, finding.change.node_id)
        current = best.get(key)
        if current is None or (finding.depth, len(finding.path)) < (current.depth,
                                                                  len(current.path)):
            best[key] = finding
    return list(best.values())


def _prioritize(findings: list[Finding]) -> list[Finding]:
    return sorted(
        findings,
        key=lambda f: (
            1 if f.affected.kind in (NodeKind.MODULE, NodeKind.REPOSITORY) else 0,
            -SEVERITY_RANK.get(f.severity.value, 0),
            f.change.qualname,
            f.depth,
            f.affected.qualname,
            f.affected.id,
        ),
    )


def _summary(findings: list[Finding], changes: ChangeSet, truncated: bool) -> dict[str, Any]:
    direct = [f for f in findings if f.depth == 1]
    tests = [f for f in findings if f.affected.kind is NodeKind.TEST]
    containers = [f for f in findings if f.affected.kind in (NodeKind.MODULE, NodeKind.REPOSITORY)]
    non_test = [f for f in findings if f.affected.kind is not NodeKind.TEST]
    high = [f for f in non_test if f.severity is Severity.HIGH]
    medium = [f for f in non_test if f.severity is Severity.MEDIUM]
    workflows = sorted({f.affected.qualname for f in findings
                        if f.affected.kind is NodeKind.WORKFLOW})
    return {
        "changed_entities": len({c.node_id for c in changes.changes}),
        "changes": len(changes.changes),
        "direct_dependencies": len(direct),
        "transitive_dependencies": max(0, len(findings) - len(direct)),
        "affected_entities": len({f.affected.id for f in findings}),
        "potential_breakages": len(high) + len(medium),
        "high_severity": len(high),
        "medium_severity": len(medium),
        "relevant_tests": len(tests),
        "container_findings": len(containers),
        "affected_workflows": workflows,
        "truncated": truncated,
    }


def explain(findings: Iterable[Finding], impact_id: str) -> dict[str, Any] | None:
    """Answer "why was this marked affected?" from persisted structured evidence."""
    for finding in findings:
        if finding.impact_id == impact_id:
            return finding.to_dict()
    return None


def neighbors(graph: Graph, symbol: str, *, limit: int = 40) -> dict[str, Any]:
    """Bounded dependency neighbourhood for ``butterfly impact --symbol``."""
    matches = graph.find(symbol)
    if not matches:
        return {"query": symbol, "matches": [], "dependents": [], "dependencies": []}
    node = matches[0]
    deps = [e for e in graph.out_edges(node.id)
            if e.kind not in (EdgeKind.DEFINES, EdgeKind.CONTAINS)]
    dependents = [e for e in graph.in_edges(node.id)
                 if e.kind not in (EdgeKind.DEFINES, EdgeKind.CONTAINS)]
    return {
        "query": symbol,
        "matches": [n.id for n in matches],
        "resolved": node.id,
        "dependents": [
            {"node": graph.nodes[e.src].qualname if e.src in graph.nodes else e.src,
             "kind": e.kind.value, "location": e.location.to_dict() if e.location else None}
            for e in dependents[:limit]
        ],
        "dependencies": [
            {"node": graph.nodes[e.dst].qualname if e.dst in graph.nodes else e.dst,
             "kind": e.kind.value, "location": e.location.to_dict() if e.location else None}
            for e in deps[:limit]
        ],
        "truncated": len(deps) > limit or len(dependents) > limit,
    }
