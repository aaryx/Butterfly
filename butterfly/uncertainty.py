"""Uncertainty and analysis coverage.

Uncertainty is a first-class output, not a footnote. The analysis status is
PARTIAL whenever a limitation could hide a consequence, and "unknown" is never
converted into "safe".
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from . import ADAPTER_VERSION
from .model import EdgeKind, Graph, NodeKind
from .source import Snapshot

BLOCKING_CATEGORIES = frozenset(
    {
        "dynamic_import",
        "dynamic_dispatch",
        "dynamic_code",
        "dynamic_api_consumer",
        "dynamic_sql",
        "unknown_name",
        "unknown_base",
        "unresolved_import",
        "unresolved_import_symbol",
        "star_import",
        "ambiguous_method",
        "ambiguous_receiver",
        "unresolved_method",
        "unparsed_sql",
        "unmatched_api_consumer",
    }
)

CODE_EXTENSIONS = (
    "js", "jsx", "ts", "tsx", "go", "rs", "java", "kt", "rb", "php", "cs", "c", "h",
    "cpp", "hpp", "swift", "sh", "bash", "ps1", "scala", "dart", "ex", "exs",
)

DOC_LIKE = ("md", "rst", "txt", "html", "css", "scss", "svg", "csv", "xml")


@dataclass
class Limitation:
    code: str
    severity: str  # info | warning | blocking
    message: str
    detail: str = ""
    count: int = 0

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "count": self.count,
        }
        if self.detail:
            payload["detail"] = self.detail
        return payload


def assess(
    *,
    new_snapshot: Snapshot,
    new_graph: Graph,
    build_coverage: dict[str, Any],
    unresolved: list[dict[str, Any]],
    parse_errors: list[dict[str, Any]],
    truncated: bool,
    truncation_reasons: Iterable[str] = (),
    git_notes: Iterable[str] = (),
    contract_notes: Iterable[str] = (),
) -> dict[str, Any]:
    """Produce limitations, coverage and an explicit analysis status."""
    limitations: list[Limitation] = []

    if parse_errors:
        limitations.append(
            Limitation(
                code="PARSE_ERRORS",
                severity="blocking",
                message="some Python files could not be parsed, so their dependencies are unknown",
                count=len(parse_errors),
                detail=", ".join(sorted({str(e.get("path", "")) for e in parse_errors})[:5]),
            )
        )

    blocking = [u for u in unresolved if u.get("blocking", True)]
    blocking_categories = sorted({u.get("category", "unknown") for u in blocking})
    if blocking:
        dynamic = [c for c in blocking_categories if c.startswith("dynamic_") or c in
                   ("unknown_name", "unknown_base", "ambiguous_method")]
        limitations.append(
            Limitation(
                code="UNRESOLVED_REFERENCES",
                severity="blocking" if any(c in BLOCKING_CATEGORIES for c in blocking_categories)
                else "warning",
                message="some dependencies could not be resolved; runtime behaviour may differ "
                        "from the graph",
                count=len(blocking),
                detail="categories: " + ", ".join(blocking_categories[:8]),
            )
        )
        if dynamic:
            limitations.append(
                Limitation(
                    code="DYNAMIC_CONSTRUCTS",
                    severity="blocking",
                    message="dynamically selected code was detected and cannot be analysed "
                            "statically",
                    count=len(dynamic),
                    detail="categories: " + ", ".join(dynamic),
                )
            )

    informational = len(unresolved) - len(blocking)
    if informational:
        limitations.append(
            Limitation(
                code="LOCAL_RECEIVER_CALLS",
                severity="info",
                message="method calls on locally-typed values are not resolved (no type inference)",
                count=informational,
                detail="these are not repository dependencies unless the value is a service object",
            )
        )
    instance_calls = sum(1 for u in unresolved if u.get("category") == "instance_attribute")
    if instance_calls:
        limitations.append(
            Limitation(
                code="INSTANCE_ATTRIBUTES_UNTRACKED",
                severity="info",
                message="calls on instance attributes (self.x.method()) are not resolved because "
                        "attribute types are not tracked",
                count=instance_calls,
            )
        )

    unsupported_code = 0
    for entry in new_snapshot.entries:
        if entry.classification != "unsupported":
            continue
        language = (entry.language or "").lower()
        extension = language.split(":")[-1].lstrip(".")
        if extension in CODE_EXTENSIONS:
            unsupported_code += 1
    if unsupported_code:
        limitations.append(
            Limitation(
                code="UNSUPPORTED_LANGUAGES",
                severity="blocking",
                message="code in languages without an adapter is not analysed",
                count=unsupported_code,
                detail="supported languages in this release: python",
            )
        )

    generated = sum(1 for e in new_snapshot.entries if e.classification == "generated")
    if generated:
        limitations.append(
            Limitation(
                code="GENERATED_FILES_EXCLUDED",
                severity="warning",
                message="generated files were excluded from analysis",
                count=generated,
                detail="set include_generated=true in .butterfly/config.json to analyse them",
            )
        )

    if truncated:
        limitations.append(
            Limitation(
                code="ANALYSIS_TRUNCATED",
                severity="blocking",
                message="analysis budgets were reached; results are incomplete",
                count=len(list(truncation_reasons)) or 1,
                detail="; ".join(sorted(set(truncation_reasons))[:4]),
            )
        )

    for note in git_notes:
        limitations.append(Limitation(code="GIT_CONTEXT", severity="warning", message=note,
                                      count=1))
    for note in contract_notes:
        limitations.append(Limitation(code="CONTRACT_CONTEXT", severity="warning", message=note,
                                      count=1))

    tests = sum(1 for node in new_graph.nodes.values() if node.kind is NodeKind.TEST)
    if tests == 0 and any(node.kind is not NodeKind.TEST for node in new_graph.nodes.values()):
        limitations.append(
            Limitation(
                code="NO_TESTS_DETECTED",
                severity="warning",
                message="no tests were detected, so test impact selection cannot constrain the run",
                count=0,
            )
        )

    limitations.append(
        Limitation(
            code="STATIC_ANALYSIS_ONLY",
            severity="info",
            message="consequences are static predictions; no repository code was executed and no "
                    "runtime evidence was imported",
            count=0,
        )
    )

    status = "PARTIAL" if any(item.severity == "blocking" for item in limitations) else "COMPLETE"

    coverage = dict(build_coverage)
    coverage["analysis_status"] = status
    coverage["adapter_version"] = ADAPTER_VERSION
    coverage["tests_detected"] = tests
    coverage["limitations_by_code"] = {
        item.code: item.count for item in limitations
    }
    coverage.setdefault("files_classification", dict(sorted(new_snapshot.stats.items())))

    return {
        "status": status,
        "items": [item.to_dict() for item in limitations],
        "blocking_count": sum(1 for item in limitations if item.severity == "blocking"),
        "coverage": coverage,
    }


def coverage_report(graph: Graph, build_coverage: dict[str, Any],
                    snapshot: Snapshot) -> dict[str, Any]:
    """Explicit denominators for every ratio Butterfly publishes."""
    edges = list(graph.edges.values())
    calls = [e for e in edges if e.kind is EdgeKind.CALLS]
    tests = [e for e in edges if e.kind is EdgeKind.TESTS]
    external = [n for n in graph.nodes.values() if n.kind is NodeKind.EXTERNAL]
    modules = [n for n in graph.nodes.values() if n.kind is NodeKind.MODULE]
    return {
        "schema_version": 1,
        "snapshot": snapshot.snapshot_id,
        "files": dict(sorted(snapshot.stats.items())),
        "entities": graph.stats(),
        "call_resolution": {
            "attempted_call_sites": build_coverage.get("call_sites", 0),
            "resolved_call_edges": build_coverage.get("call_edges", 0),
            "rate": build_coverage.get("call_resolution_rate"),
            "rate_excluding_local_receivers": build_coverage.get(
                "call_resolution_rate_excluding_local_receivers"),
            "denominator_note": "all syntactic call sites in analysed Python files",
        },
        "unresolved": {
            "total": build_coverage.get("unresolved_total", 0),
            "blocking": build_coverage.get("unresolved_blocking", 0),
            "by_category": build_coverage.get("unresolved_by_category", {}),
        },
        "graph": {
            "call_edges": len(calls),
            "test_edges": len(tests),
            "external_modules": len(external),
            "modules": len(modules),
            "resolution_split": build_coverage.get("edges", {}),
        },
        "note": "Ratios use the stated denominators. Butterfly does not publish a single "
                "'accuracy percentage'.",
    }
