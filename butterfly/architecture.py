"""Declarative architectural governance engine and baseline-aware rule evaluator."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any

from .config import CONFIG_DIR
from .errors import ConfigError
from .graph import strongly_connected_components
from .model import CONTAINMENT_EDGES, Edge, EdgeKind, Graph, Node, NodeKind
from .semdiff import ChangeSet
from .util import sanitize, stable_digest

ARCHITECTURE_FILE = "architecture.json"
ARCHITECTURE_SCHEMA_VERSION = 1

_ALLOWED_TOP_KEYS = {"schema_version", "layers", "rules"}
_ALLOWED_RULE_TYPES = {
    "forbid_dependency",
    "layer_order",
    "service_isolation",
    "no_cycles",
    "public_api_only",
    "critical_module_guard",
}
_ALLOWED_SEVERITIES = {"error", "warning", "info"}
_ALLOWED_SELECTOR_KEYS = {"path_prefix", "module_prefix", "service", "internal_only"}


@dataclass(frozen=True)
class ArchitectureRule:
    rule_id: str
    rule_type: str
    severity: str = "error"
    description: str = ""
    from_selector: dict[str, Any] = field(default_factory=dict)
    to_selector: dict[str, Any] = field(default_factory=dict)
    allow_edge_kinds: tuple[str, ...] = ()
    params: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.rule_id,
            "type": self.rule_type,
            "severity": self.severity,
            "description": self.description,
            "from": dict(self.from_selector),
            "to": dict(self.to_selector),
            "allow_edge_kinds": list(self.allow_edge_kinds),
            "params": dict(self.params),
        }


@dataclass
class ArchitectureSpec:
    schema_version: int = ARCHITECTURE_SCHEMA_VERSION
    layers: list[dict[str, Any]] = field(default_factory=list)
    rules: list[ArchitectureRule] = field(default_factory=list)


def architecture_path(root: str) -> str:
    return os.path.join(os.path.abspath(root), CONFIG_DIR, ARCHITECTURE_FILE)


def _validate_selector(raw: Any, context: str) -> dict[str, Any]:
    if not raw:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{context} selector must be an object")
    unknown = sorted(set(raw) - _ALLOWED_SELECTOR_KEYS)
    if unknown:
        raise ConfigError(f"unknown selector key(s) in {context}: {', '.join(unknown)}")
    out: dict[str, Any] = {}
    for k, v in raw.items():
        if k == "internal_only":
            out[k] = bool(v)
        elif isinstance(v, list):
            out[k] = [sanitize(str(x).strip(), 160) for x in v if str(x).strip()]
        else:
            out[k] = [sanitize(str(v).strip(), 160)] if str(v).strip() else []
    return out


def parse_architecture_spec(data: Any) -> ArchitectureSpec:
    if not isinstance(data, dict):
        raise ConfigError("architecture manifest must be a JSON object")
    unknown = sorted(set(data) - _ALLOWED_TOP_KEYS)
    if unknown:
        raise ConfigError(f"unknown architecture keys: {', '.join(unknown)}")
    sv = data.get("schema_version", 1)
    if sv != ARCHITECTURE_SCHEMA_VERSION:
        raise ConfigError(f"unsupported architecture schema_version {sv!r}")

    layers: list[dict[str, Any]] = []
    for idx, layer in enumerate(data.get("layers") or []):
        if not isinstance(layer, dict) or not str(layer.get("name") or "").strip():
            raise ConfigError(f"architecture layer #{idx} requires non-empty 'name'")
        sel = _validate_selector(
            {k: v for k, v in layer.items() if k != "name"}, f"layer[{idx}]"
        )
        layers.append({"name": sanitize(str(layer["name"]), 80), "selector": sel, "rank": idx})

    rules: list[ArchitectureRule] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(data.get("rules") or []):
        if not isinstance(item, dict):
            raise ConfigError(f"architecture rule #{idx} must be an object")
        rid = sanitize(str(item.get("id") or f"ARCH-R{idx + 1}"), 64)
        if rid in seen_ids:
            raise ConfigError(f"duplicate architecture rule id: {rid}")
        seen_ids.add(rid)
        rtype = str(item.get("type") or "")
        if rtype not in _ALLOWED_RULE_TYPES:
            raise ConfigError(f"unsupported architecture rule type {rtype!r}")
        sev = str(item.get("severity") or "error")
        if sev not in _ALLOWED_SEVERITIES:
            raise ConfigError(f"invalid architecture severity {sev!r}")
        allow_edges = tuple(str(e) for e in (item.get("allow_edge_kinds") or []))
        rules.append(
            ArchitectureRule(
                rule_id=rid,
                rule_type=rtype,
                severity=sev,
                description=sanitize(str(item.get("description") or ""), 200),
                from_selector=_validate_selector(item.get("from"), f"{rid}.from"),
                to_selector=_validate_selector(item.get("to"), f"{rid}.to"),
                allow_edge_kinds=allow_edges,
                params=dict(item.get("params") or {}),
            )
        )
    return ArchitectureSpec(schema_version=sv, layers=layers, rules=rules)


def load_architecture_spec(root: str) -> ArchitectureSpec:
    path = architecture_path(root)
    if not os.path.exists(path):
        return ArchitectureSpec()
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"architecture.json invalid JSON (line {exc.lineno})") from exc
    except OSError as exc:
        raise ConfigError(f"cannot read architecture.json: {exc.strerror}") from exc
    return parse_architecture_spec(data)


def _node_path(node: Node) -> str:
    return (node.location.path if node.location else "").replace("\\", "/")


def _matches_selector(node: Node, selector: dict[str, Any]) -> bool:
    if not selector:
        return True
    path = _node_path(node)
    local_qn = str(node.meta.get("local_qualname") or node.qualname)
    if "::" in local_qn:
        local_qn = local_qn.split("::", 1)[1]
    svc = str(node.meta.get("service") or "")

    prefixes = selector.get("path_prefix") or []
    if prefixes:
        norm_prefixes = [p.replace("\\", "/").lstrip("./").rstrip("/") for p in prefixes if p]
        if not any(
            path == npf or path.startswith(npf + "/")
            for npf in norm_prefixes
        ):
            return False

    mod_prefixes = selector.get("module_prefix") or []
    if mod_prefixes:
        if not any(local_qn == m or local_qn.startswith(m + ".") for m in mod_prefixes):
            return False

    services = selector.get("service") or []
    if services and svc not in services:
        return False

    if selector.get("internal_only"):
        parts = path.split("/") + local_qn.split(".")
        if not any(pt.startswith("_") or pt == "internal" for pt in parts if pt):
            return False

    return True


def _layer_for_node(node: Node, layers: list[dict[str, Any]]) -> dict[str, Any] | None:
    for layer in layers:
        if layer["selector"] and _matches_selector(node, layer["selector"]):
            return layer
    return None


def detect_cycles(graph: Graph) -> list[list[str]]:
    """Detect non-containment dependency cycles deterministically."""
    dep_sccs = strongly_connected_components(
        graph,
        edge_filter=lambda e: e.kind not in CONTAINMENT_EDGES and e.kind is not EdgeKind.TESTS,
    )
    cycles: list[list[str]] = []
    for scc in dep_sccs:
        if len(scc) > 1:
            qns = sorted(graph.nodes[nid].qualname for nid in scc if nid in graph.nodes)
            if len(qns) > 1:
                cycles.append(qns)
    cycles.sort()
    return cycles


def _evaluate_snapshot(
    graph: Graph,
    spec: ArchitectureSpec,
    change_set: ChangeSet | None = None,
) -> list[dict[str, Any]]:
    """Evaluate all configured architecture rules on a single graph."""
    raw: list[dict[str, Any]] = []
    dep_edges = [
        e for e in sorted(graph.edges.values(), key=lambda x: x.id)
        if e.kind not in CONTAINMENT_EDGES and e.kind is not EdgeKind.TESTS
    ]

    for rule in spec.rules:
        if rule.rule_type == "forbid_dependency":
            for edge in dep_edges:
                if edge.kind.value in rule.allow_edge_kinds:
                    continue
                src = graph.nodes.get(edge.src)
                dst = graph.nodes.get(edge.dst)
                if src is None or dst is None:
                    continue
                if _matches_selector(src, rule.from_selector) and _matches_selector(dst, rule.to_selector):
                    vid = "ARCH-" + stable_digest([rule.rule_id, edge.id])[:10]
                    raw.append({
                        "violation_id": vid,
                        "rule_id": rule.rule_id,
                        "rule_type": rule.rule_type,
                        "severity": rule.severity,
                        "edge_kind": edge.kind.value,
                        "src": src.qualname,
                        "dst": dst.qualname,
                        "location": edge.location.to_dict() if edge.location else None,
                        "message": f"{src.qualname} --{edge.kind.value}--> {dst.qualname} violates {rule.rule_id}",
                        "remediation": rule.description or "Remove or invert the forbidden dependency.",
                    })

        elif rule.rule_type == "layer_order" and spec.layers:
            strict_adj = bool(rule.params.get("strict_adjacent", False))
            for edge in dep_edges:
                if edge.kind.value in rule.allow_edge_kinds:
                    continue
                src = graph.nodes.get(edge.src)
                dst = graph.nodes.get(edge.dst)
                if src is None or dst is None:
                    continue
                l_src = _layer_for_node(src, spec.layers)
                l_dst = _layer_for_node(dst, spec.layers)
                if l_src is None or l_dst is None:
                    continue
                diff = l_dst["rank"] - l_src["rank"]
                bad = diff < 0 or (strict_adj and diff > 1)
                if bad:
                    vid = "ARCH-" + stable_digest([rule.rule_id, edge.id])[:10]
                    raw.append({
                        "violation_id": vid,
                        "rule_id": rule.rule_id,
                        "rule_type": rule.rule_type,
                        "severity": rule.severity,
                        "edge_kind": edge.kind.value,
                        "src": src.qualname,
                        "dst": dst.qualname,
                        "src_layer": l_src["name"],
                        "dst_layer": l_dst["name"],
                        "location": edge.location.to_dict() if edge.location else None,
                        "message": (
                            f"Layer violation ({l_src['name']} -> {l_dst['name']}): "
                            f"{src.qualname} --{edge.kind.value}--> {dst.qualname}"
                        ),
                        "remediation": f"Dependencies must flow downwards across ordered layers.",
                    })

        elif rule.rule_type == "service_isolation":
            allowed_cross = set(rule.allow_edge_kinds) | {
                EdgeKind.EXPOSES_API.value,
                EdgeKind.CONSUMES_API.value,
                EdgeKind.PUBLISHES.value,
                EdgeKind.SUBSCRIBES.value,
                EdgeKind.DEPENDS_ON.value,
            }
            for edge in dep_edges:
                if edge.kind.value in allowed_cross:
                    continue
                src = graph.nodes.get(edge.src)
                dst = graph.nodes.get(edge.dst)
                if src is None or dst is None:
                    continue
                s_svc = str(src.meta.get("service") or "")
                d_svc = str(dst.meta.get("service") or "")
                if s_svc and d_svc and s_svc != d_svc and dst.kind not in (
                    NodeKind.ENDPOINT, NodeKind.EVENT, NodeKind.EXTERNAL
                ):
                    vid = "ARCH-" + stable_digest([rule.rule_id, edge.id])[:10]
                    raw.append({
                        "violation_id": vid,
                        "rule_id": rule.rule_id,
                        "rule_type": rule.rule_type,
                        "severity": rule.severity,
                        "edge_kind": edge.kind.value,
                        "src": src.qualname,
                        "dst": dst.qualname,
                        "location": edge.location.to_dict() if edge.location else None,
                        "message": f"Cross-service private coupling ({s_svc} -> {d_svc}): {src.qualname} -> {dst.qualname}",
                        "remediation": "Communicate across services via versioned APIs, events, or declared SDK packages.",
                    })

        elif rule.rule_type == "public_api_only":
            for edge in dep_edges:
                if edge.kind.value in rule.allow_edge_kinds:
                    continue
                src = graph.nodes.get(edge.src)
                dst = graph.nodes.get(edge.dst)
                if src is None or dst is None:
                    continue
                dst_path = _node_path(dst)
                dst_qn = dst.qualname.split("::", 1)[-1]
                is_private = (
                    "/internal/" in f"/{dst_path}/"
                    or "._" in dst_qn
                    or dst.name.startswith("_")
                )
                same_file = _node_path(src) == dst_path
                if is_private and not same_file and _matches_selector(dst, rule.to_selector):
                    vid = "ARCH-" + stable_digest([rule.rule_id, edge.id])[:10]
                    raw.append({
                        "violation_id": vid,
                        "rule_id": rule.rule_id,
                        "rule_type": rule.rule_type,
                        "severity": rule.severity,
                        "edge_kind": edge.kind.value,
                        "src": src.qualname,
                        "dst": dst.qualname,
                        "location": edge.location.to_dict() if edge.location else None,
                        "message": f"{src.qualname} accesses non-public internal target {dst.qualname}",
                        "remediation": "Import or call only exported public API surfaces.",
                    })

        elif rule.rule_type == "no_cycles":
            for cyc in detect_cycles(graph):
                vid = "ARCH-" + stable_digest([rule.rule_id, "|".join(cyc)])[:10]
                raw.append({
                    "violation_id": vid,
                    "rule_id": rule.rule_id,
                    "rule_type": rule.rule_type,
                    "severity": rule.severity,
                    "edge_kind": "cycle",
                    "src": cyc[0],
                    "dst": cyc[-1],
                    "members": cyc,
                    "location": None,
                    "message": f"Dependency cycle across {len(cyc)} entities: " + " <-> ".join(cyc[:4]),
                    "remediation": "Break the cycle by extracting a shared interface or inverting one edge.",
                })

        elif rule.rule_type == "critical_module_guard" and change_set is not None:
            for ch in change_set.changes:
                cnode = graph.nodes.get(ch.node_id)
                if cnode is None:
                    cnode = Node(
                        id=ch.node_id,
                        kind=NodeKind(ch.node_kind),
                        qualname=ch.qualname,
                        name=ch.qualname.split(".")[-1],
                    )
                if _matches_selector(cnode, rule.to_selector or rule.from_selector):
                    vid = "ARCH-" + stable_digest([rule.rule_id, ch.change_id])[:10]
                    raw.append({
                        "violation_id": vid,
                        "rule_id": rule.rule_id,
                        "rule_type": rule.rule_type,
                        "severity": rule.severity,
                        "edge_kind": ch.category,
                        "src": ch.qualname,
                        "dst": ch.qualname,
                        "location": {"path": ch.path, "line": ch.line},
                        "message": f"Protected critical entity modified ({ch.category}): {ch.qualname}",
                        "remediation": rule.description or "Requires architecture review sign-off.",
                    })

    # Deterministic deduplication by violation_id
    by_id: dict[str, dict[str, Any]] = {}
    for v in raw:
        by_id.setdefault(v["violation_id"], v)
    return sorted(by_id.values(), key=lambda x: (x["rule_id"], x["violation_id"]))


def evaluate_architecture(
    old_graph: Graph | None,
    new_graph: Graph,
    spec: ArchitectureSpec,
    *,
    change_set: ChangeSet | None = None,
) -> dict[str, Any]:
    """Evaluate architecture rules with explicit baseline diffing (new vs existing vs resolved)."""
    new_list = _evaluate_snapshot(new_graph, spec, change_set=change_set)
    old_list = _evaluate_snapshot(old_graph, spec, change_set=None) if old_graph is not None else []

    old_ids = {v["violation_id"] for v in old_list}
    new_ids = {v["violation_id"] for v in new_list}

    annotated: list[dict[str, Any]] = []
    for v in new_list:
        entry = dict(v)
        entry["state"] = "new" if (old_graph is None or v["violation_id"] not in old_ids) else "existing"
        annotated.append(entry)

    resolved = []
    for v in old_list:
        if v["violation_id"] not in new_ids:
            entry = dict(v)
            entry["state"] = "resolved"
            resolved.append(entry)

    new_errors = [v for v in annotated if v["state"] == "new" and v["severity"] == "error"]
    cycles = detect_cycles(new_graph)
    return {
        "schema_version": ARCHITECTURE_SCHEMA_VERSION,
        "rules_count": len(spec.rules),
        "verdict": "FAIL" if new_errors else "PASS",
        "summary": {
            "total": len(annotated),
            "new": sum(1 for v in annotated if v["state"] == "new"),
            "existing": sum(1 for v in annotated if v["state"] == "existing"),
            "resolved": len(resolved),
            "new_errors": len(new_errors),
            "cycles": len(cycles),
        },
        "violations": annotated,
        "resolved_violations": resolved,
        "cycles": cycles,
    }

