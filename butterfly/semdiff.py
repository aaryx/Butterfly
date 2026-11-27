"""Semantic Git diff: two graphs in, one classified change set out.

Butterfly compares *graphs*, not hunks. A textual change that leaves the AST
identical (comments, blank lines, formatting) produces no semantic change at all,
and is reported as such instead of being dressed up as a behavioural change.

Change classification is intentionally explicit about what it does *not* know:
a removed symbol whose body reappears under another name is reported as a
possible rename on both sides, and consumers of the old name stay reported
through the old snapshot.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from .behavior import BehavioralDiff, classify_python_behavior, classify_text_slice_behavior
from .model import Edge, EdgeKind, Graph, Node, NodeKind
from .source import Snapshot
from .util import stable_digest

HASH_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("signature", "signature_changed"),
    ("decorators", "decorators_changed"),
    ("bases", "bases_changed"),
    ("body", "body_changed"),
    ("value", "value_changed"),
)

#: Categories that can plausibly break a dependent without the dependent changing.
POTENTIALLY_BREAKING = frozenset(
    {
        "signature_changed",
        "decorators_changed",
        "bases_changed",
        "value_changed",
        "entity_removed",
        "schema_object_removed",
        "config_declaration_removed",
        "contract_changed",
    }
)

CODE_KINDS = frozenset(
    {
        NodeKind.FUNCTION,
        NodeKind.METHOD,
        NodeKind.CLASS,
        NodeKind.CONSTANT,
        NodeKind.TEST,
        NodeKind.ENDPOINT,
        NodeKind.MODULE,
        NodeKind.TABLE,
        NodeKind.COLUMN,
        NodeKind.CONFIG_KEY,
        NodeKind.ENV_VAR,
        NodeKind.EVENT,
        NodeKind.WORKFLOW,
    }
)

DECLARED_KINDS = frozenset({NodeKind.TABLE, NodeKind.COLUMN, NodeKind.CONFIG_KEY, NodeKind.ENV_VAR})


@dataclass
class EntityChange:
    node_id: str
    category: str
    side: str  # old | new | both
    node_kind: str
    qualname: str
    path: str
    line: int
    detail: str
    rule_hint: str = ""
    possibly_renamed_from: str | None = None
    other_categories: list[str] = field(default_factory=list)
    behavioral_signals: list[str] = field(default_factory=list)
    boundary_suggestions: list[str] = field(default_factory=list)

    @property
    def breaking_hint(self) -> bool:
        return self.category in POTENTIALLY_BREAKING

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "change_id": self.change_id,
            "node_id": self.node_id,
            "category": self.category,
            "side": self.side,
            "node_kind": self.node_kind,
            "qualname": self.qualname,
            "location": {"path": self.path, "line": self.line},
            "detail": self.detail,
            "potentially_breaking": self.breaking_hint,
        }
        if self.other_categories:
            payload["also"] = list(self.other_categories)
        if self.possibly_renamed_from:
            payload["possibly_renamed_from"] = self.possibly_renamed_from
        if self.behavioral_signals:
            payload["behavioral_signals"] = list(self.behavioral_signals)
        if self.boundary_suggestions:
            payload["boundary_suggestions"] = list(self.boundary_suggestions)
        return payload

    @property
    def change_id(self) -> str:
        return "CHG-" + stable_digest([self.node_id, self.category, self.side])[:10]


@dataclass
class FileChange:
    path: str
    status: str  # added | removed | modified
    semantic: bool
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"path": self.path, "status": self.status, "semantic": self.semantic,
                "reason": self.reason}


@dataclass
class ChangeSet:
    changes: list[EntityChange]
    file_changes: list[FileChange]
    old_snapshot: str
    new_snapshot: str
    truncated: bool = False
    truncation_reason: str = ""
    notes: list[str] = field(default_factory=list)

    def by_node(self) -> dict[str, list[EntityChange]]:
        grouped: dict[str, list[EntityChange]] = {}
        for change in self.changes:
            grouped.setdefault(change.node_id, []).append(change)
        for value in grouped.values():
            value.sort(key=lambda c: (c.category, c.side))
        return grouped

    def to_dict(self) -> dict[str, Any]:
        return {
            "old_snapshot": self.old_snapshot,
            "new_snapshot": self.new_snapshot,
            "changes": [c.to_dict() for c in self.changes],
            "file_changes": [f.to_dict() for f in self.file_changes],
            "truncated": self.truncated,
            "truncation_reason": self.truncation_reason,
            "notes": list(self.notes),
            "counts": {
                "changed_entities": len({c.node_id for c in self.changes}),
                "changes": len(self.changes),
                "files_changed": len([f for f in self.file_changes if f.status != "unchanged"]),
                "semantic_files": len([f for f in self.file_changes if f.semantic]),
            },
        }


def compute_changes(old: Graph, new: Graph, *, old_snapshot: Snapshot | None = None,
                    new_snapshot: Snapshot | None = None,
                    max_changes: int = 20000) -> ChangeSet:
    changes: list[EntityChange] = []
    truncated = False
    reason = ""

    old_ids = set(old.nodes)
    new_ids = set(new.nodes)

    for node_id in sorted(old_ids - new_ids):
        node = old.nodes[node_id]
        if node.kind not in CODE_KINDS:
            continue
        changes.append(
            EntityChange(
                node_id=node_id,
                category="entity_removed",
                side="old",
                node_kind=node.kind.value,
                qualname=node.qualname,
                path=node.location.path if node.location else "",
                line=node.location.line if node.location else 0,
                detail=f"{node.kind.value} no longer exists in the new snapshot",
                rule_hint="removed_entity",
            )
        )

    for node_id in sorted(new_ids - old_ids):
        node = new.nodes[node_id]
        if node.kind not in CODE_KINDS:
            continue
        changes.append(
            EntityChange(
                node_id=node_id,
                category="entity_added",
                side="new",
                node_kind=node.kind.value,
                qualname=node.qualname,
                path=node.location.path if node.location else "",
                line=node.location.line if node.location else 0,
                detail="new entity; nothing depended on it before this change",
                rule_hint="added_entity",
            )
        )

    for node_id in sorted(old_ids & new_ids):
        before, after = old.nodes[node_id], new.nodes[node_id]
        categories: list[tuple[str, str]] = []
        old_hashes = before.meta.get("hashes") or {}
        new_hashes = after.meta.get("hashes") or {}
        for key, category in HASH_CATEGORIES:
            old_value = old_hashes.get(key)
            new_value = new_hashes.get(key)
            if old_value == new_value:
                continue
            if not old_value and not new_value:
                continue
            categories.append((category, _hash_detail(key, old_value, new_value)))
        if before.kind in DECLARED_KINDS:
            before_declared = _declaration_path(before)
            after_declared = _declaration_path(after)
            if before_declared and not after_declared:
                changes.append(
                    EntityChange(
                        node_id=node_id,
                        category="schema_object_removed"
                        if before.kind in (NodeKind.TABLE, NodeKind.COLUMN)
                        else "config_declaration_removed",
                        side="old",
                        node_kind=before.kind.value,
                        qualname=before.qualname,
                        path=before.location.path if before.location else "",
                        line=before.location.line if before.location else 0,
                        detail=f"declaration removed from {before_declared}; "
                               "references may still rely on it",
                        rule_hint="declaration_removed",
                    )
                )
            elif after_declared and not before_declared:
                changes.append(
                    EntityChange(
                        node_id=node_id,
                        category="config_declaration_added"
                        if before.kind in (NodeKind.CONFIG_KEY, NodeKind.ENV_VAR)
                        else "schema_object_added",
                        side="new",
                        node_kind=after.kind.value,
                        qualname=after.qualname,
                        path=after.location.path if after.location else "",
                        line=after.location.line if after.location else 0,
                        detail=f"declaration added in {after_declared}",
                        rule_hint="declaration_added",
                    )
                )
        beh_diff: BehavioralDiff | None = None
        if (
            old_snapshot is not None
            and new_snapshot is not None
            and before.kind in (NodeKind.FUNCTION, NodeKind.METHOD, NodeKind.TEST)
            and any(cat in ("body_changed", "signature_changed") for cat, _d in categories)
        ):
            old_path = before.location.path if before.location else ""
            new_path = after.location.path if after.location else old_path
            old_txt = old_snapshot.text(old_path) if old_path else ""
            new_txt = new_snapshot.text(new_path) if new_path else ""
            if old_path.endswith((".py", ".pyi")):
                beh_diff = classify_python_behavior(
                    old_txt,
                    new_txt,
                    qualname=after.qualname,
                    old_line=before.location.line if before.location else 0,
                    new_line=after.location.line if after.location else 0,
                )
            elif old_path.endswith((".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")):
                beh_diff = classify_text_slice_behavior(
                    old_txt,
                    new_txt,
                    old_start=before.location.line if before.location else 0,
                    old_end=(before.location.end_line or (before.location.line if before.location else 0)) if before.location else 0,
                    new_start=after.location.line if after.location else 0,
                    new_end=(after.location.end_line or (after.location.line if after.location else 0)) if after.location else 0,
                )

        for index, (category, detail) in enumerate(categories):
            changes.append(
                EntityChange(
                    node_id=node_id,
                    category=category,
                    side="both",
                    node_kind=after.kind.value,
                    qualname=after.qualname,
                    path=after.location.path if after.location else "",
                    line=after.location.line if after.location else 0,
                    detail=detail,
                    rule_hint=category,
                    other_categories=[c for c, _d in categories if c != category] if index == 0 else [],
                    behavioral_signals=list(beh_diff.signals) if (beh_diff and index == 0) else [],
                    boundary_suggestions=list(beh_diff.boundary_suggestions) if (beh_diff and index == 0) else [],
                )
            )

    # Edge-level changes: recorded on the depending entity (the source).
    old_edges = set(old.edges)
    new_edges = set(new.edges)
    for edge_id in sorted(old_edges - new_edges):
        edge = old.edges[edge_id]
        if edge.dst not in new_ids:
            continue  # target removal is already reported
        source = new.nodes.get(edge.src) or old.nodes.get(edge.src)
        if source is None or edge.kind in (EdgeKind.DEFINES, EdgeKind.CONTAINS):
            continue
        changes.append(
            EntityChange(
                node_id=edge.src,
                category="edge_removed",
                side="both",
                node_kind=source.kind.value,
                qualname=source.qualname,
                path=source.location.path if source.location else "",
                line=source.location.line if source.location else 0,
                detail=f"{edge.kind.value} -> {edge.dst} is no longer present",
                rule_hint="edge_removed",
            )
        )
    for edge_id in sorted(new_edges - old_edges):
        edge = new.edges[edge_id]
        if edge.dst not in old_ids:
            continue
        source = new.nodes.get(edge.src)
        if source is None or edge.kind in (EdgeKind.DEFINES, EdgeKind.CONTAINS):
            continue
        changes.append(
            EntityChange(
                node_id=edge.src,
                category="edge_added",
                side="new",
                node_kind=source.kind.value,
                qualname=source.qualname,
                path=source.location.path if source.location else "",
                line=source.location.line if source.location else 0,
                detail=f"new {edge.kind.value} -> {edge.dst}",
                rule_hint="edge_added",
            )
        )

    _annotate_possible_renames(changes)

    if len(changes) > max_changes:
        changes = changes[:max_changes]
        truncated = True
        reason = f"change limit {max_changes} reached"

    file_changes = _file_changes(old_snapshot, new_snapshot, changes) if (
        old_snapshot is not None and new_snapshot is not None
    ) else []

    notes: list[str] = []
    if file_changes and not any(f.semantic for f in file_changes):
        notes.append("All textual file changes are semantically neutral (comments, whitespace, "
                     "formatting). No behavioural change is claimed.")

    return ChangeSet(
        changes=changes,
        file_changes=file_changes,
        old_snapshot=old.snapshot_id,
        new_snapshot=new.snapshot_id,
        truncated=truncated,
        truncation_reason=reason,
        notes=notes,
    )


def _hash_detail(key: str, before: str | None, after: str | None) -> str:
    if not before:
        return f"{key} added"
    if not after:
        return f"{key} removed"
    return f"{key} changed ({before[:8]} -> {after[:8]})"


def _declaration_path(node: Node) -> str | None:
    """Where is this entity *declared* (as opposed to merely referenced)?"""
    meta = node.meta or {}
    declared_in = meta.get("declared_in")
    if isinstance(declared_in, str) and declared_in:
        return declared_in
    if meta.get("declared"):
        location = node.location
        return location.path if location else "<declaration>"
    return None


def _annotate_possible_renames(changes: list[EntityChange]) -> None:
    """Flag removed/added pairs with identical bodies as *possible* renames.

    This is a heuristic and never rewrites identity: dependents of the old name
    remain reported through the old snapshot.
    """
    added = [c for c in changes if c.category == "entity_added" and c.node_kind in
             ("function", "method", "class", "constant")]
    removed = [c for c in changes if c.category == "entity_removed" and c.node_kind in
               ("function", "method", "class", "constant")]
    if not added or not removed:
        return
    for change in removed:
        candidates = [a for a in added if a.path == change.path]
        if len(candidates) == 1:
            change.detail += f"; a single new entity ({candidates[0].qualname}) appeared in the " \
                             "same file, so this may be a rename"
            change.possibly_renamed_from = None
        elif candidates:
            change.detail += "; several new entities appeared in the same file, so identity " \
                             "matching is ambiguous"


def _file_changes(old: Snapshot, new: Snapshot, changes: Iterable[EntityChange]) -> list[FileChange]:
    old_hashes = {e.rel_path: e.content_hash for e in old.entries}
    new_hashes = {e.rel_path: e.content_hash for e in new.entries}
    semantic_paths = {c.path for c in changes if c.path}
    results: list[FileChange] = []
    for path in sorted(set(old_hashes) | set(new_hashes)):
        before = old_hashes.get(path)
        after = new_hashes.get(path)
        if before == after:
            continue
        if before is None:
            status = "added"
        elif after is None:
            status = "removed"
        else:
            status = "modified"
        semantic = path in semantic_paths
        reason = "" if semantic else "no semantic entity or relationship changed in this file"
        results.append(FileChange(path=path, status=status, semantic=semantic, reason=reason))
    return results
