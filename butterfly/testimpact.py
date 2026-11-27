"""Test impact intelligence.

Butterfly *selects* tests; it never runs repository code. The selection is
conservative: anything that makes static evidence unreliable forces a full-suite
fallback rather than a narrow, confident-looking plan.

The output always states that unselected tests are not proven safe.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from .impact import Finding, ImpactReport
from .model import NodeKind
from .semdiff import ChangeSet

#: Files whose change invalidates fine-grained static selection.
FULL_SUITE_PATTERNS = (
    "conftest.py",
    "pytest.ini",
    "tox.ini",
    "setup.cfg",
    "pyproject.toml",
    "requirements.txt",
    "requirements-dev.txt",
    "poetry.lock",
    "uv.lock",
    "butterfly/config.json",
    ".butterfly/config.json",
    ".butterfly/policy.json",
    ".butterfly/workflows.json",
)


@dataclass
class TestSelection:
    selected: list[dict[str, Any]] = field(default_factory=list)
    full_suite_required: bool = False
    triggers: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "full_suite_required": self.full_suite_required,
            "selected": self.selected,
            "triggers": self.triggers,
            "notes": self.notes,
            "selected_count": len(self.selected),
            "guarantee": "Unselected tests are NOT proven safe. This is a static selection "
                         "plan, not a statement about test outcomes.",
        }


def select(report: ImpactReport, changes: ChangeSet,
           *, config_notes: Iterable[str] = ()) -> TestSelection:
    selection = TestSelection()
    seen: dict[str, dict[str, Any]] = {}
    for finding in report.findings:
        if finding.affected.kind is not NodeKind.TEST:
            continue
        entry = seen.get(finding.affected.id)
        if entry is None:
            seen[finding.affected.id] = {
                "test": finding.affected.qualname,
                "node_id": finding.affected.id,
                "path": finding.affected.location.path if finding.affected.location else "",
                "direct": finding.depth == 1,
                "selection_class": "direct" if finding.depth == 1 else "transitive",
                "confidence": finding.confidence.value,
                "via": sorted({finding.change.qualname}),
                "impact_ids": [finding.impact_id],
                "rule": finding.rule,
            }
        else:
            entry["direct"] = entry["direct"] or finding.depth == 1
            if finding.change.qualname not in entry["via"]:
                entry["via"].append(finding.change.qualname)
            entry["impact_ids"].append(finding.impact_id)
    selection.selected = sorted(seen.values(), key=lambda e: (e["path"], e["test"]))

    for change in changes.file_changes:
        path = change.path.replace("\\", "/")
        if any(path.endswith(pattern) or path == pattern for pattern in FULL_SUITE_PATTERNS):
            selection.full_suite_required = True
            selection.triggers.append(f"shared test/build/configuration file changed: {path}")
    if changes.truncated:
        selection.full_suite_required = True
        selection.triggers.append("change set was truncated")
    if report.summary.get("truncated"):
        selection.full_suite_required = True
        selection.triggers.append("impact traversal was truncated")
    if not selection.selected and not selection.full_suite_required:
        selection.notes.append(
            "No test has a detected static dependency on the changed entities. This is not "
            "evidence that no test can fail."
        )
    for note in config_notes:
        selection.notes.append(note)
    selection.notes.append(
        "Static selection cannot see dynamically constructed test dependencies; "
        "run the full suite when the change touches shared infrastructure."
    )
    return selection


def apply_uncertainty(selection: TestSelection, unresolved: list[dict[str, Any]]) -> TestSelection:
    """Blocking unresolved constructs in the affected region force a full run."""
    blocking = [u for u in unresolved if u.get("blocking", True)]
    if blocking:
        selection.full_suite_required = True
        categories = sorted({u.get("category", "unknown") for u in blocking})
        selection.triggers.append(
            "unresolved references make narrow selection unsafe: " + ", ".join(categories[:6])
        )
    return selection
