"""Core domain model: typed nodes, typed edges and snapshot-scoped graphs.

Design rules encoded here
-------------------------
* Every edge has exactly one direction and one meaning:
  ``dependent -> dependency`` for dependency edges (``CALLS``, ``IMPORTS``,
  ``REFERENCES``, ``INHERITS``, ``READS``, ``WRITES``, ``CONFIGURES``,
  ``TESTS``, ``DEPENDS_ON``, ``CONSUMES_API``), and ``container -> member`` for
  structural edges (``DEFINES``, ``CONTAINS``), and ``provider -> surface`` for
  ``EXPOSES_API`` (a handler publishes an endpoint). See docs/GRAPH_MODEL.md.
* Namespaces are never merged by bare name: identifiers include the module
  qualified path, and colliding identifiers are disambiguated with a path hash.
* A graph is immutable per snapshot; snapshots are never mixed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable

from .util import canonical_json, sanitize, stable_digest


class NodeKind(str, Enum):
    REPOSITORY = "repository"
    MODULE = "module"
    FUNCTION = "function"
    METHOD = "method"
    CLASS = "class"
    CONSTANT = "constant"
    TEST = "test"
    ENDPOINT = "endpoint"
    TABLE = "table"
    COLUMN = "column"
    MIGRATION = "migration"
    CONFIG_KEY = "config_key"
    ENV_VAR = "env_var"
    EVENT = "event"
    WORKFLOW = "workflow"
    EXTERNAL = "external"


class EdgeKind(str, Enum):
    DEFINES = "defines"
    CONTAINS = "contains"
    IMPORTS = "imports"
    CALLS = "calls"
    REFERENCES = "references"
    INHERITS = "inherits"
    READS = "reads"
    WRITES = "writes"
    PUBLISHES = "publishes"
    SUBSCRIBES = "subscribes"
    EXPOSES_API = "exposes_api"
    CONSUMES_API = "consumes_api"
    CONFIGURES = "configures"
    TESTS = "tests"
    DEPENDS_ON = "depends_on"


#: Structural edges describe containment only. Propagating a change through them
#: would inflate every local edit into a repository-wide impact, so the impact
#: engine never traverses them (see docs/GRAPH_MODEL.md#propagation-semantics).
CONTAINMENT_EDGES: frozenset[EdgeKind] = frozenset({EdgeKind.DEFINES, EdgeKind.CONTAINS})

#: Edge kinds whose meaning is "source depends on target".
DEPENDENCY_EDGES: frozenset[EdgeKind] = frozenset(
    {
        EdgeKind.IMPORTS,
        EdgeKind.CALLS,
        EdgeKind.REFERENCES,
        EdgeKind.INHERITS,
        EdgeKind.READS,
        EdgeKind.WRITES,
        EdgeKind.PUBLISHES,
        EdgeKind.SUBSCRIBES,
        EdgeKind.CONSUMES_API,
        EdgeKind.CONFIGURES,
        EdgeKind.TESTS,
        EdgeKind.DEPENDS_ON,
    }
)


class Resolution(str, Enum):
    """How an edge came to exist."""

    RESOLVED = "resolved"
    INFERRED = "inferred"
    DECLARED = "declared"


class Confidence(str, Enum):
    """Evidence grade. Never a calibrated probability."""

    OBSERVED = "verified_by_observed_behavior"
    STATIC = "statically_resolved"
    DECLARED = "explicitly_declared"
    HEURISTIC = "heuristically_inferred"
    UNRESOLVED = "unresolved"


class ConsequenceKind(str, Enum):
    CONFIRMED_DEPENDENCY = "confirmed_dependency"
    POTENTIAL = "potential_consequence"
    UNRESOLVED = "unresolved_consequence"


class Severity(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"
    UNKNOWN = "unknown"


SEVERITY_RANK = {
    Severity.HIGH.value: 3,
    Severity.MEDIUM.value: 2,
    Severity.LOW.value: 1,
    Severity.INFO.value: 0,
    Severity.UNKNOWN.value: 1,
}


@dataclass(frozen=True)
class Location:
    path: str
    line: int = 0
    end_line: int | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"path": self.path, "line": self.line}
        if self.end_line is not None:
            payload["end_line"] = self.end_line
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Location | None":
        if not data:
            return None
        return cls(
            path=str(data.get("path", "")),
            line=int(data.get("line", 0) or 0),
            end_line=data.get("end_line"),
        )


@dataclass
class Node:
    id: str
    kind: NodeKind
    name: str
    qualname: str
    location: Location | None = None
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind.value,
            "name": self.name,
            "qualname": self.qualname,
        }
        if self.location is not None:
            payload["location"] = self.location.to_dict()
        if self.meta:
            payload["meta"] = self.meta
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Node":
        return cls(
            id=str(data["id"]),
            kind=NodeKind(data["kind"]),
            name=str(data["name"]),
            qualname=str(data["qualname"]),
            location=Location.from_dict(data.get("location")),
            meta=dict(data.get("meta") or {}),
        )


@dataclass
class Edge:
    src: str
    dst: str
    kind: EdgeKind
    method: str
    resolution: Resolution = Resolution.RESOLVED
    confidence: Confidence = Confidence.STATIC
    location: Location | None = None
    note: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def id(self) -> str:
        return f"{self.src}|{self.kind.value}|{self.dst}"

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "src": self.src,
            "dst": self.dst,
            "kind": self.kind.value,
            "method": self.method,
            "resolution": self.resolution.value,
            "confidence": self.confidence.value,
        }
        if self.location is not None:
            payload["location"] = self.location.to_dict()
        if self.note:
            payload["note"] = self.note
        if self.meta:
            payload["meta"] = self.meta
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Edge":
        return cls(
            src=str(data["src"]),
            dst=str(data["dst"]),
            kind=EdgeKind(data["kind"]),
            method=str(data.get("method", "unknown")),
            resolution=Resolution(data.get("resolution", "resolved")),
            confidence=Confidence(data.get("confidence", "statically_resolved")),
            location=Location.from_dict(data.get("location")),
            note=str(data.get("note", "")),
            meta=dict(data.get("meta") or {}),
        )


class Graph:
    """A snapshot-scoped directed multigraph with deduplicated edges.

    Edges are deduplicated by ``(src, kind, dst)``. When two extraction paths
    report the same relationship, the first one in deterministic (path, line)
    order is kept and the others are recorded as corroboration.
    """

    def __init__(self, snapshot_id: str, label: str = "") -> None:
        self.snapshot_id = snapshot_id
        self.label = label
        self.nodes: dict[str, Node] = {}
        self.edges: dict[str, Edge] = {}
        self._out: dict[str, list[str]] = {}
        self._in: dict[str, list[str]] = {}
        self.diagnostics: list[dict[str, Any]] = []
        self._conflicts: list[dict[str, Any]] = []

    # -- construction ---------------------------------------------------
    def add_node(self, node: Node) -> bool:
        existing = self.nodes.get(node.id)
        if existing is not None:
            if existing.kind is not node.kind or existing.location != node.location:
                self._conflicts.append(
                    {
                        "code": "W_IDENTITY_COLLISION",
                        "message": "two entities produced the same identifier",
                        "id": node.id,
                        "kept": existing.location.to_dict() if existing.location else None,
                        "dropped": node.location.to_dict() if node.location else None,
                    }
                )
                return False
            return True
        self.nodes[node.id] = node
        self._out.setdefault(node.id, [])
        self._in.setdefault(node.id, [])
        return True

    def add_edge(self, edge: Edge) -> bool:
        if edge.src not in self.nodes or edge.dst not in self.nodes:
            # Referential integrity is an invariant, not a suggestion.
            self._conflicts.append(
                {
                    "code": "W_DANGLING_EDGE",
                    "message": "edge dropped: endpoint is not a node in this snapshot",
                    "edge": edge.id,
                }
            )
            return False
        existing = self.edges.get(edge.id)
        if existing is not None:
            existing.meta.setdefault("corroborated_by", [])
            method = f"{edge.method}@{edge.location.path}:{edge.location.line}" if edge.location else edge.method
            if method not in existing.meta["corroborated_by"]:
                existing.meta["corroborated_by"].append(method)
            return False
        self.edges[edge.id] = edge
        self._out[edge.src].append(edge.id)
        self._in[edge.dst].append(edge.id)
        return True

    def finalize(self) -> "Graph":
        for bucket in list(self._out.values()) + list(self._in.values()):
            bucket.sort()
        self.diagnostics.extend(self._conflicts)
        return self

    # -- queries --------------------------------------------------------
    def node(self, node_id: str) -> Node | None:
        return self.nodes.get(node_id)

    def out_edges(self, node_id: str) -> list[Edge]:
        return [self.edges[eid] for eid in self._out.get(node_id, ())]

    def in_edges(self, node_id: str) -> list[Edge]:
        return [self.edges[eid] for eid in self._in.get(node_id, ())]

    def nodes_of_kind(self, *kinds: NodeKind) -> list[Node]:
        allowed = {k.value for k in kinds}
        return [n for n in self.nodes.values() if n.kind.value in allowed]

    def edges_of_kind(self, *kinds: EdgeKind) -> list[Edge]:
        allowed = {k.value for k in kinds}
        return [e for e in self.edges.values() if e.kind.value in allowed]

    def find(self, needle: str) -> list[Node]:
        """Resolve a user-supplied symbol query to nodes (never guesses)."""
        needle = needle.strip()
        if needle in self.nodes:
            return [self.nodes[needle]]
        exact = [n for n in self.nodes.values() if n.qualname == needle or n.name == needle]
        if exact:
            return sorted(exact, key=lambda n: n.id)
        suffix = [n for n in self.nodes.values() if n.qualname.endswith("." + needle)]
        return sorted(suffix, key=lambda n: n.id)

    # -- serialisation --------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "label": self.label,
            "nodes": [n.to_dict() for n in sorted(self.nodes.values(), key=lambda n: n.id)],
            "edges": [e.to_dict() for e in sorted(self.edges.values(), key=lambda e: e.id)],
            "diagnostics": list(self.diagnostics),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Graph":
        graph = cls(str(data["snapshot_id"]), str(data.get("label", "")))
        for node_data in data.get("nodes", []):
            graph.add_node(Node.from_dict(node_data))
        for edge_data in data.get("edges", []):
            graph.add_edge(Edge.from_dict(edge_data))
        graph.diagnostics = list(data.get("diagnostics") or [])
        return graph.finalize()

    def digest(self) -> str:
        """Content digest used to prove canonical equality (cache equivalence)."""
        payload = {
            "nodes": [n.to_dict() for n in sorted(self.nodes.values(), key=lambda n: n.id)],
            "edges": [e.to_dict() for e in sorted(self.edges.values(), key=lambda e: e.id)],
        }
        return stable_digest([canonical_json(payload)])

    def stats(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for node in self.nodes.values():
            counts[node.kind.value] = counts.get(node.kind.value, 0) + 1
        edge_counts: dict[str, int] = {}
        for edge in self.edges.values():
            edge_counts[edge.kind.value] = edge_counts.get(edge.kind.value, 0) + 1
        return {
            "nodes": len(self.nodes),
            "edges": len(self.edges),
            "nodes_by_kind": dict(sorted(counts.items())),
            "edges_by_kind": dict(sorted(edge_counts.items())),
        }


def make_node_id(kind: NodeKind, qualname: str, path_hint: str | None = None) -> str:
    """Build a deterministic identifier.

    ``path_hint`` is appended only when the caller detected a collision, so the
    common identifier stays stable across unrelated refactors.
    """
    base = f"{kind.value}:{qualname}"
    if path_hint:
        return f"{base}#{stable_digest([path_hint])[:8]}"
    return base


def endpoint_qualname(method: str, path: str) -> str:
    return f"{method.upper()} {path}"


def summarize_nodes(nodes: Iterable[Node], limit: int = 10) -> str:
    ordered = sorted(nodes, key=lambda n: n.id)
    names = [sanitize(n.qualname, 80) for n in ordered[:limit]]
    if len(ordered) > limit:
        names.append(f"+{len(ordered) - limit} more")
    return ", ".join(names)
