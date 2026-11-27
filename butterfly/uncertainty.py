"""Uncertainty and analysis coverage.

Uncertainty is a first-class output, not a footnote. The analysis status is
PARTIAL whenever a limitation could hide a consequence, and "unknown" is never
converted into "safe".
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from . import ADAPTER_VERSION
from .graph import forward_bfs, reverse_bfs
from .model import EdgeKind, Graph, NodeKind
from .source import Snapshot

SCOPE_RELEVANT = "RELEVANT"
SCOPE_POTENTIALLY_RELEVANT = "POTENTIALLY_RELEVANT"
SCOPE_OUT_OF_SCOPE = "OUT_OF_SCOPE_WITH_EVIDENCE"
SCOPE_GLOBAL_UNKNOWN = "GLOBAL_UNKNOWN"

BLOCKING_CATEGORIES = frozenset(
    {
        "dynamic_import",
        "dynamic_dispatch",
        "dynamic_code",
        "dynamic_api_consumer",
        "dynamic_event",
        "dynamic_sql",
        "unknown_name",
        "unknown_base",
        "unresolved_import",
        "unresolved_import_symbol",
        "star_import",
        "ambiguous_method",
        "ambiguous_receiver",
        "ambiguous_endpoint",
        "unsupported_backend",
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
    old_graph: Graph | None = None,
    change_set: Any = None,
    findings: Iterable[Any] = (),
    old_unresolved: Iterable[dict[str, Any]] = (),
) -> dict[str, Any]:
    """Produce limitations, coverage, global completeness, and change-scoped relevance."""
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
                   ("unknown_name", "unknown_base", "ambiguous_method", "ambiguous_receiver")]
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

    unsupported_paths: list[str] = []
    for entry in new_snapshot.entries:
        if entry.classification != "unsupported":
            continue
        language = (entry.language or "").lower()
        extension = language.split(":")[-1].lstrip(".")
        if extension in CODE_EXTENSIONS:
            unsupported_paths.append(entry.rel_path)
    unsupported_code = len(unsupported_paths)
    if unsupported_code:
        limitations.append(
            Limitation(
                code="UNSUPPORTED_LANGUAGES",
                severity="blocking",
                message="code in languages without an adapter is not analysed",
                count=unsupported_code,
                detail="supported languages in this release: python, typescript, javascript",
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
    scope_doc = _assess_change_scope(
        new_graph=new_graph,
        old_graph=old_graph,
        change_set=change_set,
        findings=list(findings),
        blocking_unresolved=blocking,
        old_unresolved=[u for u in old_unresolved if u.get("blocking", True)],
        parse_errors=parse_errors,
        unsupported_paths=unsupported_paths,
        truncated=truncated,
        truncation_reasons=list(truncation_reasons),
    )

    coverage = dict(build_coverage)
    coverage["analysis_status"] = status
    coverage["change_analysis_status"] = scope_doc["change_status"]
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
        "blocking_codes": sorted({item.code for item in limitations if item.severity == "blocking"}),
        "scope": scope_doc,
        "coverage": coverage,
    }


def _module_for_path(graph: Graph | None, rel_path: str) -> str:
    if graph is not None:
        for node in graph.nodes.values():
            if node.kind is NodeKind.MODULE and node.location and node.location.path == rel_path:
                return node.qualname
    norm = rel_path.replace("\\", "/")
    if norm.endswith(".py"):
        norm = norm[:-3]
    if norm.endswith("/__init__"):
        norm = norm[:-9]
    return norm.replace("/", ".")


def _connected_modules(graphs: Iterable[Graph | None], seed_modules: set[str]) -> set[str]:
    connected: set[str] = set(seed_modules)
    for graph in graphs:
        if graph is None:
            continue
        seed_ids = [
            node.id for node in graph.nodes.values()
            if node.kind is NodeKind.MODULE and node.qualname in seed_modules
        ]
        if not seed_ids:
            continue
        for direction_fn in (forward_bfs, reverse_bfs):
            res = direction_fn(
                graph,
                seed_ids,
                edge_filter=lambda e: e.kind in (
                    EdgeKind.IMPORTS, EdgeKind.CALLS, EdgeKind.REFERENCES,
                    EdgeKind.INHERITS, EdgeKind.READS, EdgeKind.WRITES,
                    EdgeKind.PUBLISHES, EdgeKind.SUBSCRIBES, EdgeKind.CONSUMES_API,
                    EdgeKind.EXPOSES_API, EdgeKind.CONFIGURES, EdgeKind.TESTS,
                ),
                max_depth=6,
                max_nodes=500,
            )
            for nid in res.order:
                node = graph.nodes.get(nid)
                if node is None:
                    continue
                if node.kind is NodeKind.MODULE:
                    connected.add(node.qualname)
                elif node.location and node.location.path:
                    connected.add(_module_for_path(graph, node.location.path))
    return connected


def _assess_change_scope(
    *,
    new_graph: Graph,
    old_graph: Graph | None,
    change_set: Any,
    findings: list[Any],
    blocking_unresolved: list[dict[str, Any]],
    old_unresolved: list[dict[str, Any]],
    parse_errors: list[dict[str, Any]],
    unsupported_paths: list[str],
    truncated: bool,
    truncation_reasons: list[str],
) -> dict[str, Any]:
    """Classify repository uncertainty items relative to the change set."""
    changes = list(getattr(change_set, "changes", []) or [])
    file_changes = list(getattr(change_set, "file_changes", []) or [])
    changed_paths = {c.path for c in changes if getattr(c, "path", "")} | {
        fc.path for fc in file_changes if getattr(fc, "path", "")
    }
    changed_qualnames = {c.qualname for c in changes if getattr(c, "qualname", "")}
    changed_node_ids = {c.node_id for c in changes if getattr(c, "node_id", "")}
    affected_node_ids = {
        f.affected.id for f in findings if getattr(f, "affected", None) is not None
    }
    semantic_changes = [
        c for c in changes if getattr(c, "category", "") != "docstring_changed"
    ]

    changed_modules: set[str] = set()
    for path in changed_paths:
        mod = _module_for_path(new_graph, path)
        if not mod and old_graph is not None:
            mod = _module_for_path(old_graph, path)
        if mod:
            changed_modules.add(mod)
    changed_packages = {m.split(".")[0] for m in changed_modules if m}
    changed_short_names = {q.split(".")[-1] for q in changed_qualnames if q}

    connected_modules = _connected_modules((new_graph, old_graph), changed_modules)
    for nid in affected_node_ids | changed_node_ids:
        node = new_graph.nodes.get(nid) or (old_graph.nodes.get(nid) if old_graph else None)
        if node and node.location and node.location.path:
            connected_modules.add(_module_for_path(new_graph, node.location.path))

    has_public_code_change = any(
        getattr(c, "node_kind", "") in ("function", "method", "class", "constant")
        and not getattr(c, "qualname", "").split(".")[-1].startswith("_")
        for c in semantic_changes
    )
    has_schema_change = any(
        getattr(c, "category", "").startswith("schema_object")
        or getattr(c, "node_kind", "") in ("table", "column", "migration")
        for c in semantic_changes
    )
    has_api_change = any(
        getattr(c, "category", "") == "contract_changed"
        or getattr(c, "node_kind", "") == "endpoint"
        for c in semantic_changes
    )
    has_config_change = any(
        getattr(c, "category", "").startswith("config_declaration")
        or getattr(c, "node_kind", "") in ("config_key", "env_var")
        for c in semantic_changes
    )
    has_event_change = any(
        getattr(c, "node_kind", "") == "event" for c in semantic_changes
    )
    has_cross_layer_change = (
        has_schema_change or has_api_change or has_config_change or has_event_change
    )
    has_workflow_change = any(
        getattr(c, "node_kind", "") == "workflow" for c in semantic_changes
    )

    items: list[dict[str, Any]] = []
    exclusions: list[dict[str, Any]] = []

    def record(classification: str, kind: str, code_or_cat: str, path: str,
               rule: str, evidence: str, *, expression: str = "",
               snapshot: str = "head") -> None:
        entry = {
            "classification": classification,
            "kind": kind,
            "category": code_or_cat,
            "path": path,
            "expression": expression,
            "snapshot": snapshot,
            "rule": rule,
            "evidence": evidence,
        }
        if classification == SCOPE_OUT_OF_SCOPE:
            exclusions.append(entry)
        else:
            items.append(entry)

    if truncated:
        record(
            SCOPE_RELEVANT, "limitation", "ANALYSIS_TRUNCATED", "",
            "SCOPE-TRUNCATION",
            "analysis or traversal budget was exhausted: "
            + (", ".join(sorted(set(truncation_reasons))[:3]) or "budget reached"),
        )

    for err in parse_errors:
        epath = str(err.get("path", ""))
        if epath in changed_paths:
            record(
                SCOPE_RELEVANT, "limitation", "PARSE_ERRORS", epath,
                "SCOPE-DIRECT-PARSE-ERROR",
                f"modified file {epath} failed to parse",
            )
        elif not semantic_changes:
            record(
                SCOPE_OUT_OF_SCOPE, "limitation", "PARSE_ERRORS", epath,
                "SCOPE-NO-SEMANTIC-CHANGE",
                "modified files contain zero semantic changes and parsed cleanly",
            )
        else:
            record(
                SCOPE_POTENTIALLY_RELEVANT, "limitation", "PARSE_ERRORS", epath,
                "SCOPE-UNPARSED-FILE",
                f"unparsed file {epath} has unknown imports that could depend on the change",
            )

    if unsupported_paths:
        if not semantic_changes:
            for upath in unsupported_paths[:20]:
                record(
                    SCOPE_OUT_OF_SCOPE, "limitation", "UNSUPPORTED_LANGUAGES", upath,
                    "SCOPE-NO-SEMANTIC-CHANGE",
                    "no semantic Python changes occurred",
                )
        elif has_cross_layer_change or any(
            up.split("/")[0] in changed_packages for up in unsupported_paths
        ):
            for upath in unsupported_paths[:20]:
                record(
                    SCOPE_POTENTIALLY_RELEVANT, "limitation", "UNSUPPORTED_LANGUAGES", upath,
                    "SCOPE-CROSS-LAYER-OR-SHARED-PACKAGE",
                    "non-Python code could consume changed contract/schema/config or shares package root",
                )
        else:
            for upath in unsupported_paths[:20]:
                record(
                    SCOPE_OUT_OF_SCOPE, "limitation", "UNSUPPORTED_LANGUAGES", upath,
                    "SCOPE-NO-CROSS-LAYER-CONTRACT-CHANGE",
                    f"change affects internal Python symbols only with no contract/schema/config/event changes ({upath})",
                )

    combined_unresolved: list[dict[str, Any]] = list(blocking_unresolved) + list(old_unresolved)
    for u in combined_unresolved:
        cat = str(u.get("category", "unknown"))
        upath = str(u.get("path", ""))
        enclosing = str(u.get("enclosing", ""))
        expr = str(u.get("expression", ""))
        snap = str(u.get("snapshot", "head"))
        cands = set(u.get("candidates") or [])
        umod = _module_for_path(new_graph, upath)
        if not umod and old_graph is not None:
            umod = _module_for_path(old_graph, upath)
        upkg = umod.split(".")[0] if umod else ""

        if not semantic_changes and not truncated:
            record(
                SCOPE_OUT_OF_SCOPE, "unresolved", cat, upath,
                "SCOPE-NO-SEMANTIC-CHANGE",
                "modified files contain zero semantic changes",
                expression=expr, snapshot=snap,
            )
            continue

        if upath in changed_paths or enclosing in changed_qualnames:
            cls = SCOPE_POTENTIALLY_RELEVANT if snap == "old" else SCOPE_RELEVANT
            record(
                cls, "unresolved", cat, upath,
                "SCOPE-HISTORICAL-UNCERTAINTY" if snap == "old" else "SCOPE-DIRECT-CHANGE",
                f"unresolved construct in changed path/entity ({upath})",
                expression=expr, snapshot=snap,
            )
            continue

        if cands & (changed_node_ids | affected_node_ids):
            record(
                SCOPE_POTENTIALLY_RELEVANT, "unresolved", cat, upath,
                "SCOPE-CANDIDATE-MATCH",
                "candidate target intersects changed or affected entities",
                expression=expr, snapshot=snap,
            )
            continue

        if cat in ("dynamic_import", "dynamic_dispatch", "dynamic_code"):
            if has_public_code_change or has_cross_layer_change or umod in connected_modules:
                record(
                    SCOPE_POTENTIALLY_RELEVANT, "unresolved", cat, upath,
                    "SCOPE-UNBOUNDED-DYNAMIC",
                    "unbounded dynamic construct could invoke or alter changed public symbol",
                    expression=expr, snapshot=snap,
                )
            else:
                record(
                    SCOPE_OUT_OF_SCOPE, "unresolved", cat, upath,
                    "SCOPE-PRIVATE-ISOLATED-CHANGE",
                    f"change modifies only private/non-public symbols with no connection to {umod}",
                    expression=expr, snapshot=snap,
                )
            continue

        if cat in ("dynamic_sql", "unparsed_sql"):
            if has_schema_change or umod in connected_modules:
                record(
                    SCOPE_POTENTIALLY_RELEVANT, "unresolved", cat, upath,
                    "SCOPE-SQL-LAYER-OVERLAP",
                    "schema changed or dynamic SQL module is connected to changed scope",
                    expression=expr, snapshot=snap,
                )
            else:
                record(
                    SCOPE_OUT_OF_SCOPE, "unresolved", cat, upath,
                    "SCOPE-DISJOINT-SQL-LAYER",
                    f"change does not alter tables/columns and {umod} has no import/call path to changed modules",
                    expression=expr, snapshot=snap,
                )
            continue

        if cat in ("dynamic_api_consumer", "unmatched_api_consumer"):
            if has_api_change or umod in connected_modules:
                record(
                    SCOPE_POTENTIALLY_RELEVANT, "unresolved", cat, upath,
                    "SCOPE-API-LAYER-OVERLAP",
                    "endpoint/contract changed or dynamic API consumer module connects to change",
                    expression=expr, snapshot=snap,
                )
            else:
                record(
                    SCOPE_OUT_OF_SCOPE, "unresolved", cat, upath,
                    "SCOPE-DISJOINT-API-LAYER",
                    f"change does not alter API endpoints/contracts and {umod} is disconnected from change",
                    expression=expr, snapshot=snap,
                )
            continue

        if cat == "star_import":
            target_tokens = {t.strip(".") for t in expr.replace("from ", "").split(" import")[0].split(".") if t}
            if umod in connected_modules or upkg in changed_packages or (target_tokens & (changed_packages | changed_short_names)):
                record(
                    SCOPE_POTENTIALLY_RELEVANT, "unresolved", cat, upath,
                    "SCOPE-CONNECTED-STAR-IMPORT",
                    f"wildcard import in {umod} shares package or import graph with changed scope",
                    expression=expr, snapshot=snap,
                )
            else:
                record(
                    SCOPE_OUT_OF_SCOPE, "unresolved", cat, upath,
                    "SCOPE-DISJOINT-STAR-IMPORT",
                    f"wildcard import in {umod} is confined to disjoint package {upkg}",
                    expression=expr, snapshot=snap,
                )
            continue

        # Bounded static unresolved references (imports, attributes, methods, workflow members)
        expr_tokens = {
            tok for tok in expr.replace("()", "").replace("from ", "").replace(" import ", ".").split(".")
            if tok
        }
        if (
            umod in connected_modules
            or upkg in changed_packages
            or (expr_tokens & (changed_packages | changed_short_names))
            or (cat == "unresolved_workflow_member" and has_workflow_change)
        ):
            record(
                SCOPE_POTENTIALLY_RELEVANT, "unresolved", cat, upath,
                "SCOPE-CONNECTED-MODULE",
                f"unresolved reference in {umod or upath} overlaps changed package, import neighborhood, or symbol names",
                expression=expr, snapshot=snap,
            )
        else:
            record(
                SCOPE_OUT_OF_SCOPE, "unresolved", cat, upath,
                "SCOPE-DISJOINT-PACKAGE",
                f"module {umod or upath} (package {upkg or '?'}) and expression tokens have no graph path or package overlap with changed scope {sorted(changed_modules)}",
                expression=expr, snapshot=snap,
            )

    relevant_count = sum(1 for i in items if i["classification"] == SCOPE_RELEVANT)
    potentially_count = sum(1 for i in items if i["classification"] == SCOPE_POTENTIALLY_RELEVANT)
    global_unknown_count = sum(1 for i in items if i["classification"] == SCOPE_GLOBAL_UNKNOWN)
    relevant_unresolved_refs = sum(
        1 for i in items if i["kind"] == "unresolved"
    )
    change_status = "PARTIAL" if (relevant_count + potentially_count) > 0 else "COMPLETE"
    return {
        "change_status": change_status,
        "relevant_count": relevant_count,
        "potentially_relevant_count": potentially_count,
        "out_of_scope_count": len(exclusions),
        "global_unknown_count": global_unknown_count,
        "relevant_unresolved_references": relevant_unresolved_refs,
        "items": items[:200],
        "exclusions": exclusions[:200],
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
