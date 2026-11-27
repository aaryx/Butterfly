"""Counterfactual change simulation.

Hypothetical changes are applied to an in-memory overlay. The working tree, the
index and Git objects are never modified, and the original file hashes are
reported alongside the simulation so a caller can verify that.

Simulation is static prediction. It does not predict all possible future runtime
behaviour, and every report says so.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

from .errors import PatchError

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_DELETE_MARKERS = {"/dev/null", "dev/null"}


@dataclass
class Hunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    lines: list[str] = field(default_factory=list)  # prefixed with ' ', '-', '+', ''


@dataclass
class FilePatch:
    old_path: str
    new_path: str
    hunks: list[Hunk] = field(default_factory=list)

    @property
    def target(self) -> str:
        return self.new_path if self.new_path not in _DELETE_MARKERS else self.old_path

    @property
    def deletes_file(self) -> bool:
        return self.new_path in _DELETE_MARKERS

    @property
    def creates_file(self) -> bool:
        return self.old_path in _DELETE_MARKERS


def _clean_path(raw: str) -> str:
    path = raw.strip().split("\t")[0].strip()
    if path in _DELETE_MARKERS:
        return path
    if path.startswith(("a/", "b/")):
        path = path[2:]
    return path.replace("\\", "/")


def parse_patch(text: str) -> list[FilePatch]:
    """Parse a unified diff strictly. Malformed input raises ``PatchError``."""
    lines = text.splitlines()
    patches: list[FilePatch] = []
    index = 0
    current: FilePatch | None = None
    hunk: Hunk | None = None
    while index < len(lines):
        line = lines[index]
        if line.startswith("--- "):
            if index + 1 >= len(lines) or not lines[index + 1].startswith("+++ "):
                raise PatchError("malformed patch: '---' header without '+++' header",
                                 hint="provide a unified diff (git diff output)")
            old_path = _clean_path(line[4:])
            new_path = _clean_path(lines[index + 1][4:])
            current = FilePatch(old_path=old_path, new_path=new_path)
            patches.append(current)
            hunk = None
            index += 2
            continue
        if line.startswith("@@ "):
            if current is None:
                raise PatchError("malformed patch: hunk before file header")
            match = _HUNK_RE.match(line)
            if not match:
                raise PatchError(f"malformed hunk header: {line[:60]}")
            hunk = Hunk(
                old_start=int(match.group(1)),
                old_count=int(match.group(2) or 1),
                new_start=int(match.group(3)),
                new_count=int(match.group(4) or 1),
            )
            current.hunks.append(hunk)
            index += 1
            continue
        if hunk is not None and (line.startswith((" ", "-", "+")) or line == ""):
            hunk.lines.append(line if line else " ")
            index += 1
            continue
        if line.startswith("\\ No newline"):
            index += 1
            continue
        index += 1
    if not patches:
        raise PatchError("no file changes found in patch")
    return patches


def apply_patches(files: dict[str, str], patches: Iterable[FilePatch]) -> tuple[dict[str, str | None], list[str]]:
    """Apply patches in memory. Returns ``(overrides, applied_notes)``.

    ``None`` marks a deleted file. Any mismatch aborts the whole simulation: a
    partially applied patch would produce a graph that corresponds to no real
    source state.
    """
    overrides: dict[str, str | None] = {}
    notes: list[str] = []
    current = dict(files)
    for patch in patches:
        path = patch.target
        if patch.creates_file:
            original = ""
        else:
            original = current.get(path)
            if original is None:
                raise PatchError(
                    f"patch targets a file that is not in the analysed snapshot: {path}",
                    hint="apply the patch against the same base the analysis used",
                )
        if patch.deletes_file and not patch.hunks:
            overrides[path] = None
            current.pop(path, None)
            notes.append(f"deleted {path}")
            continue
        updated = _apply_hunks(original, patch.hunks, path)
        overrides[path] = updated
        current[path] = updated
        notes.append(f"patched {path} ({len(patch.hunks)} hunk(s))")
    return overrides, notes


def _apply_hunks(original: str, hunks: list[Hunk], path: str) -> str:
    original_lines = original.splitlines()
    trailing_newline = original.endswith("\n")
    result: list[str] = []
    cursor = 0
    for hunk in hunks:
        start = max(0, hunk.old_start - 1)
        if start < cursor:
            raise PatchError(f"overlapping hunks in {path}")
        if start > len(original_lines):
            raise PatchError(
                f"hunk start {hunk.old_start} is beyond the end of {path} "
                f"({len(original_lines)} lines)")
        result.extend(original_lines[cursor:start])
        position = start
        for raw in hunk.lines:
            prefix = raw[:1]
            content = raw[1:]
            if prefix == " ":
                if position >= len(original_lines) or original_lines[position] != content:
                    raise PatchError(
                        f"context mismatch in {path} at line {position + 1}",
                        detail=f"expected {content!r}, found "
                               f"{original_lines[position]!r}" if position < len(original_lines)
                               else "end of file reached",
                    )
                result.append(content)
                position += 1
            elif prefix == "-":
                if position >= len(original_lines) or original_lines[position] != content:
                    raise PatchError(
                        f"removal mismatch in {path} at line {position + 1}",
                        hint="the patch does not apply to this snapshot",
                    )
                position += 1
            elif prefix == "+":
                result.append(content)
            else:
                raise PatchError(f"unsupported diff line in {path}: {raw[:40]!r}")
        cursor = position
    result.extend(original_lines[cursor:])
    text = "\n".join(result)
    if trailing_newline and result:
        text += "\n"
    return text
