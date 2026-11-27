"""Source snapshots: filesystem, Git tree and Git index.

A snapshot is an immutable mapping of repository-relative path to bytes plus the
classification of each path. Snapshots never mix: the old and new side of a
comparison have distinct identities, and every node/edge carries the snapshot
it belongs to.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

from . import discovery as disc
from .config import Config
from .errors import GitError
from . import gitutil
from .util import canonical_json, stable_digest, to_posix


@dataclass
class Snapshot:
    label: str
    snapshot_id: str
    files: dict[str, bytes]
    entries: list[disc.DiscoveredFile]
    stats: dict[str, int] = field(default_factory=dict)
    diagnostics: list[dict[str, Any]] = field(default_factory=list)
    description: str = ""

    def analysed(self) -> list[disc.DiscoveredFile]:
        return [e for e in self.entries if e.classification == "analyzed"]

    def text(self, rel_path: str) -> str:
        from .util import decode_text

        data = self.files.get(rel_path, b"")
        text, _, _ = decode_text(data)
        return text or ""

    def to_summary(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "snapshot_id": self.snapshot_id,
            "description": self.description,
            "stats": self.stats,
        }


def _snapshot_id(entries: list[disc.DiscoveredFile]) -> str:
    items = sorted(
        f"{e.rel_path}:{e.content_hash or '-'}" for e in entries if e.classification == "analyzed"
    )
    return "snap:" + stable_digest(items)[:16]


def fs_snapshot(root: str, config: Config, *, label: str = "working-tree") -> Snapshot:
    result = disc.discover(root, config)
    files: dict[str, bytes] = {}
    root_abs = os.path.abspath(root)
    for entry in result.analysed():
        absolute = os.path.join(root_abs, entry.rel_path.replace("/", os.sep))
        try:
            with open(absolute, "rb") as handle:
                files[entry.rel_path] = handle.read(config.max_file_bytes + 1)
        except OSError as exc:
            entry.classification = "unreadable"
            entry.reason = f"cannot read: {exc.strerror}"
            result.diagnostics.append(
                {"code": "W_UNREADABLE", "message": exc.strerror or "read failed",
                 "path": entry.rel_path}
            )
    result.finalize()
    return Snapshot(
        label=label,
        snapshot_id=_snapshot_id(result.files),
        files=files,
        entries=result.files,
        stats=result.stats,
        diagnostics=result.diagnostics,
        description=f"filesystem tree at {root_abs}",
    )


def git_snapshot(repo: str, rev: str, config: Config, *, label: str | None = None) -> Snapshot:
    """Read a committed tree without checking anything out."""
    from .util import decode_text  # local import keeps module import cheap

    commit = gitutil.rev_parse(repo, rev)
    tree = gitutil.ls_tree(repo, commit)
    ignore = disc.IgnoreRules()
    if config.respect_gitignore:
        blob = gitutil.cat_file_batch(repo, [f"{commit}:.gitignore"]).get(f"{commit}:.gitignore")
        if blob:
            text, _, _ = decode_text(blob)
            for line in (text or "").splitlines():
                ignore.add("", line)
    excluded = set(disc.DEFAULT_EXCLUDED_DIRS) | {e.strip("/") for e in config.exclude}
    entries: list[disc.DiscoveredFile] = []
    diagnostics: list[dict[str, Any]] = []
    wanted: list[str] = []
    for path, _sha in tree:
        rel = to_posix(path)
        if any(part in excluded for part in rel.split("/")[:-1]) or rel.split("/")[0] in excluded:
            entries.append(disc.DiscoveredFile(rel, classification="ignored",
                                               reason="excluded directory"))
            continue
        if ignore.match(rel):
            entries.append(disc.DiscoveredFile(rel, classification="ignored",
                                               reason="matched ignore rule"))
            continue
        language = disc.detect_language(rel)
        if language in (None, "unsupported", "unsupported-config"):
            entries.append(disc.DiscoveredFile(rel, classification="unsupported",
                                               reason="no adapter for this file type"))
            continue
        wanted.append(rel)
    blobs = gitutil.cat_file_batch(repo, [f"{commit}:{p}" for p in wanted])
    files: dict[str, bytes] = {}
    for rel in wanted:
        data = blobs.get(f"{commit}:{rel}")
        if data is None:
            entries.append(disc.DiscoveredFile(rel, classification="unreadable",
                                               reason="blob missing from tree"))
            continue
        entry = disc.classify(rel, data, config=config)
        entry.rel_path = rel
        entries.append(entry)
        if entry.classification == "analyzed":
            files[rel] = data
    if config.respect_gitignore and config.untracked:
        pass
    entries.sort(key=lambda e: e.rel_path)
    return Snapshot(
        label=label or f"git:{rev}",
        snapshot_id=_snapshot_id(entries),
        files=files,
        entries=entries,
        stats=_stats(entries),
        diagnostics=diagnostics,
        description=f"committed tree {commit[:12]} ({rev})",
    )


def index_snapshot(repo: str, config: Config, *, label: str = "index") -> Snapshot:
    """Read the staged content of the index (``:path`` specs, read-only)."""
    from .util import decode_text

    paths = gitutil.index_files(repo)
    excluded = set(disc.DEFAULT_EXCLUDED_DIRS) | {e.strip("/") for e in config.exclude}
    ignore = disc.IgnoreRules()
    if config.respect_gitignore:
        stage_blob = gitutil.cat_file_batch(repo, [":.gitignore"]).get(":.gitignore")
        if stage_blob:
            text, _, _ = decode_text(stage_blob)
            for line in (text or "").splitlines():
                ignore.add("", line)
    entries: list[disc.DiscoveredFile] = []
    wanted: list[str] = []
    for path in paths:
        rel = to_posix(path)
        if any(part in excluded for part in rel.split("/")[:-1]) or rel.split("/")[0] in excluded:
            entries.append(disc.DiscoveredFile(rel, classification="ignored",
                                               reason="excluded directory"))
            continue
        if ignore.match(rel):
            entries.append(disc.DiscoveredFile(rel, classification="ignored",
                                               reason="matched ignore rule"))
            continue
        language = disc.detect_language(rel)
        if language in (None, "unsupported", "unsupported-config"):
            entries.append(disc.DiscoveredFile(rel, classification="unsupported",
                                               reason="no adapter for this file type"))
            continue
        wanted.append(rel)
    blobs = gitutil.cat_file_batch(repo, [f":{p}" for p in wanted])
    files: dict[str, bytes] = {}
    for rel in wanted:
        data = blobs.get(f":{rel}")
        if data is None:
            entries.append(disc.DiscoveredFile(rel, classification="unreadable",
                                               reason="not present in index"))
            continue
        entry = disc.classify(rel, data, config=config)
        entry.rel_path = rel
        entries.append(entry)
        if entry.classification == "analyzed":
            files[rel] = data
    entries.sort(key=lambda e: e.rel_path)
    return Snapshot(
        label=label,
        snapshot_id=_snapshot_id(entries),
        files=files,
        entries=entries,
        stats=_stats(entries),
        diagnostics=[],
        description="staged index content",
    )


def overlay_snapshot(base: Snapshot, overrides: dict[str, bytes | None],
                     *, label: str) -> Snapshot:
    """Apply in-memory edits (``None`` deletes) without touching the worktree."""
    files = dict(base.files)
    entries = {e.rel_path: e for e in base.entries}
    for path, data in overrides.items():
        rel = to_posix(path)
        if data is None:
            files.pop(rel, None)
            entries.pop(rel, None)
            continue
        files[rel] = data
        entry = disc.classify(rel, data, config=Config())
        entry.rel_path = rel
        entries[rel] = entry
    ordered = sorted(entries.values(), key=lambda e: e.rel_path)
    return Snapshot(
        label=label,
        snapshot_id=_snapshot_id(ordered) + ":overlay",
        files=files,
        entries=ordered,
        stats=_stats(ordered),
        diagnostics=list(base.diagnostics),
        description=f"in-memory overlay on {base.label}",
    )


def _stats(entries: list[disc.DiscoveredFile]) -> dict[str, int]:
    stats: dict[str, int] = {}
    for entry in entries:
        stats[entry.classification] = stats.get(entry.classification, 0) + 1
    stats["total_files_seen"] = len(entries)
    return stats


def empty_snapshot(label: str = "empty") -> Snapshot:
    return Snapshot(label=label, snapshot_id="snap:" + stable_digest(["empty"])[:16],
                    files={}, entries=[], stats={"total_files_seen": 0}, diagnostics=[],
                    description="empty tree")
