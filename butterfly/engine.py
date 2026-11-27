"""Analysis pipeline: snapshots -> graphs -> semantic changes -> consequences.

Comparison semantics (also documented in docs/ANALYSIS_CONTRACT.md):

``--base A --head B``   compares the merge-base of A and B against B (so the
                        diff contains only the branch's own work). ``--direct``
                        compares A against B.
``--staged``            compares the HEAD tree against the index.
``--working-tree``      compares the HEAD tree against the filesystem.
``--snapshot``          analyses the filesystem only (no changes, no impact).

Working-tree content is never modified. Git is only read.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from . import ANALYSIS_SCHEMA_VERSION, __version__
from . import gitutil, impact as impact_mod, semdiff, uncertainty
from .config import (
    CONFIG_DIR,
    LAST_ANALYSIS_FILE,
    WORKFLOWS_FILE,
    Config,
    TraversalPolicy,
    load_config,
)
from .contracts import WorkflowDeclaration, diff_openapi, parse_openapi, parse_workflows
from .errors import ConfigError, GitError
from .graph import has_cycle
from .model import Edge, EdgeKind, Graph, Node, NodeKind, make_node_id
from .policy import evaluate as evaluate_policy, load_policy
from .pyextract import FileFacts
from .resolve import BuildResult, build_graph
from .services import load_services_file, scoped_endpoint_qualname, service_for_path
from .semdiff import ChangeSet, EntityChange, compute_changes
from .source import (
    Snapshot,
    empty_snapshot,
    fs_snapshot,
    git_snapshot,
    index_snapshot,
    overlay_snapshot,
)
from .store import FactCache
from .testimpact import TestSelection, apply_uncertainty, select as select_tests
from .util import canonical_json, stable_digest, to_posix


@dataclass
class AnalysisResult:
    document: dict[str, Any]
    old_snapshot: Snapshot
    new_snapshot: Snapshot
    old_graph: Graph
    new_graph: Graph
    change_set: ChangeSet
    impact: impact_mod.ImpactReport
    selection: TestSelection
    policy: dict[str, Any]
    build_old: BuildResult
    build_new: BuildResult

    def findings(self) -> list[impact_mod.Finding]:
        return self.impact.findings


def load_workflows(root: str) -> list[WorkflowDeclaration]:
    path = os.path.join(root, CONFIG_DIR, WORKFLOWS_FILE)
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"workflows manifest is not valid JSON (line {exc.lineno})",
            hint="fix .butterfly/workflows.json",
        ) from exc
    except OSError as exc:
        raise ConfigError(f"cannot read workflows manifest: {exc.strerror}") from exc
    return parse_workflows(data)


def _fact_provider(cache: FactCache | None) -> Callable[[Any, str, str], FileFacts]:
    from .pyextract import extract_python

    def provider(entry: Any, module: str, text: str) -> FileFacts:
        if cache is not None and entry.content_hash:
            cached = cache.get(entry.rel_path, entry.content_hash)
            if cached is not None:
                return cached
        facts = extract_python(
            entry.rel_path,
            module,
            text,
            entry.content_hash or "",
            is_package=entry.rel_path.endswith("__init__.py"),
        )
        if cache is not None and facts.status == "ok":
            cache.put(facts)
        return facts

    return provider


def _build(snapshot: Snapshot, workflows: list[WorkflowDeclaration],
           cache: FactCache | None, services: list[Any] | None = None) -> BuildResult:
    if cache is None:
        return build_graph(
            snapshot, workflows=workflows, services=services, fact_provider=_fact_provider(None)
        )
    cache.begin_batch()
    try:
        return build_graph(
            snapshot, workflows=workflows, services=services, fact_provider=_fact_provider(cache)
        )
    finally:
        cache.commit_batch()


# ---------------------------------------------------------------------------
# Snapshot selection
# ---------------------------------------------------------------------------


@dataclass
class Comparison:
    mode: str
    base_ref: str | None = None
    head_ref: str | None = None
    base_commit: str | None = None
    head_commit: str | None = None
    merge_base: str | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self, old: Snapshot, new: Snapshot) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "base_ref": self.base_ref,
            "head_ref": self.head_ref,
            "base_commit": self.base_commit,
            "head_commit": self.head_commit,
            "merge_base": self.merge_base,
            "old_snapshot": old.to_summary(),
            "new_snapshot": new.to_summary(),
            "notes": list(self.notes),
        }


def select_snapshots(root: str, config: Config, *, mode: str, base: str | None,
                     head: str | None, direct: bool) -> tuple[Snapshot, Snapshot, Comparison]:
    notes: list[str] = []
    if mode == "snapshot":
        snap = fs_snapshot(root, config)
        return snap, snap, Comparison(mode="snapshot")

    if not gitutil.is_repository(root):
        raise GitError(
            "not a Git repository",
            hint="change analysis needs Git history; run 'butterfly index' for a "
                 "single-snapshot analysis",
        )

    if mode == "base-head":
        if not base or not head:
            raise ConfigError("--base and --head are required for commit comparison")
        head_commit = gitutil.rev_parse(root, head)
        base_commit = gitutil.rev_parse(root, base)
        merge = None
        if not direct:
            merge = gitutil.merge_base(root, base_commit, head_commit)
            if merge is None:
                notes.append(
                    "no merge base found (unrelated histories or shallow clone); comparing the "
                    "base commit directly")
        old_ref = merge or base_commit
        old = git_snapshot(root, old_ref, config, label=f"git:{base}")
        new = git_snapshot(root, head_commit, config, label=f"git:{head}")
        comparison = Comparison(
            mode="base-head", base_ref=base, head_ref=head, base_commit=base_commit,
            head_commit=head_commit, merge_base=merge, notes=list(notes),
        )
        if gitutil.is_shallow(root) and merge is None:
            notes.append("repository is a shallow clone; older history may be missing")
            comparison.notes = list(notes)
        return old, new, comparison

    if mode == "staged":
        if gitutil.has_unmerged(root):
            notes.append("repository has unmerged paths; staged content may be incomplete")
        head_commit = gitutil.head_commit(root)
        if head_commit is None:
            old = empty_snapshot("unborn-head")
            notes.append("repository has no commits yet (unborn HEAD); the base tree is empty")
        else:
            old = git_snapshot(root, head_commit, config, label="git:HEAD")
        new = index_snapshot(root, config)
        return old, new, Comparison(mode="staged", base_ref="HEAD", head_ref="index",
                                    head_commit=head_commit, notes=notes)

    if mode == "working-tree":
        head_commit = gitutil.head_commit(root)
        if head_commit is None:
            old = empty_snapshot("unborn-head")
            notes.append("repository has no commits yet (unborn HEAD); the base tree is empty")
        else:
            old = git_snapshot(root, head_commit, config, label="git:HEAD")
        new = fs_snapshot(root, config, label="working-tree")
        untracked = len(gitutil.untracked_files(root)) if config.untracked else 0
        if untracked:
            notes.append(f"{untracked} untracked file(s) are included in the working-tree side")
        return old, new, Comparison(mode="working-tree", base_ref="HEAD", head_ref="working-tree",
                                    head_commit=head_commit, notes=notes)

    raise ConfigError(f"unknown comparison mode: {mode}")


# ---------------------------------------------------------------------------
# Contract changes
# ---------------------------------------------------------------------------


def contract_changes(old_snapshot: Snapshot, new_snapshot: Snapshot, old_graph: Graph,
                     new_graph: Graph) -> tuple[list[EntityChange], list[str]]:
    notes: list[str] = []
    old_artifacts = _openapi_artifacts(old_snapshot)
    new_artifacts = _openapi_artifacts(new_snapshot)
    changes: list[EntityChange] = []
    for path in sorted(set(old_artifacts) | set(new_artifacts)):
        old_text = old_artifacts.get(path)
        new_text = new_artifacts.get(path)
        old_ops = parse_openapi(old_text) if old_text else {}
        new_ops = parse_openapi(new_text) if new_text else {}
        if old_text and not old_ops:
            notes.append(f"OpenAPI artifact could not be parsed: {path}")
            continue
        if new_text and not new_ops:
            notes.append(f"OpenAPI artifact could not be parsed: {path}")
            continue
        for contract_change in diff_openapi(old_ops, new_ops):
            node_id = make_node_id(NodeKind.ENDPOINT, contract_change.endpoint)
            exists_in_new = node_id in new_graph.nodes
            changes.append(
                EntityChange(
                    node_id=node_id,
                    category="contract_changed" if exists_in_new else "entity_removed",
                    side="both" if exists_in_new else "old",
                    node_kind="endpoint",
                    qualname=contract_change.endpoint,
                    path=path,
                    line=0,
                    detail=f"{contract_change.kind}: {contract_change.detail}",
                    rule_hint="openapi_contract",
                )
            )
    return changes, notes


def _openapi_artifacts(snapshot: Snapshot) -> dict[str, str]:
    artifacts: dict[str, str] = {}
    for entry in snapshot.analysed():
        if entry.language != "config-json":
            continue
        lowered = entry.rel_path.lower()
        if "openapi" in lowered or "swagger" in lowered:
            artifacts[entry.rel_path] = snapshot.text(entry.rel_path)
    return artifacts


def _yaml_contract_note(snapshot: Snapshot) -> list[str]:
    notes: list[str] = []
    for entry in snapshot.analysed():
        if entry.language == "config-yaml" and (
                "openapi" in entry.rel_path.lower() or "swagger" in entry.rel_path.lower()):
            notes.append(
                f"YAML API contract is not parsed in this release: {entry.rel_path}")
    return notes


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


def _merge_unresolved(
    new_unresolved: list[dict[str, Any]], old_unresolved: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Keep new-snapshot unresolved records and tag disappeared old-snapshot unknowns."""
    seen = {
        (u.get("path", ""), u.get("line", 0), u.get("expression", ""), u.get("category", ""))
        for u in new_unresolved
    }
    historical: list[dict[str, Any]] = []
    for u in old_unresolved:
        key = (u.get("path", ""), u.get("line", 0), u.get("expression", ""), u.get("category", ""))
        if key not in seen:
            item = dict(u)
            item["snapshot"] = "old"
            historical.append(item)
    return list(new_unresolved), historical


def analyze_repository(
    root: str,
    *,
    mode: str = "working-tree",
    base: str | None = None,
    head: str | None = None,
    direct: bool = False,
    use_cache: bool = True,
    traversal: TraversalPolicy | None = None,
    policy: dict[str, Any] | None = None,
    scope: str = "repository",
) -> AnalysisResult:
    config = load_config(root)
    budget = traversal or config.traversal
    workflows = load_workflows(root)
    services = load_services_file(root)

    cache: FactCache | None = None
    if use_cache:
        cache = FactCache(root, config_fingerprint=config.fingerprint())

    try:
        old_snapshot, new_snapshot, comparison = select_snapshots(
            root, config, mode=mode, base=base, head=head, direct=direct)
        old_build = _build(old_snapshot, workflows, cache, services)
        new_build = _build(new_snapshot, workflows, cache, services)
        if cache is not None:
            cache.prune({e.rel_path for e in new_snapshot.analysed()})

        change_set = compute_changes(
            old_build.graph, new_build.graph,
            old_snapshot=old_snapshot, new_snapshot=new_snapshot,
        )
        contract_entities, contract_notes = contract_changes(
            old_snapshot, new_snapshot, old_build.graph, new_build.graph)
        change_set.changes.extend(contract_entities)
        change_set.notes.extend(contract_notes)

        report = impact_mod.analyze(
            old_build.graph,
            new_build.graph,
            change_set,
            max_depth=budget.max_depth,
            max_nodes=budget.max_nodes,
            max_findings=budget.max_findings,
        )
        selection = select_tests(report, change_set)
        head_unresolved, historical_unresolved = _merge_unresolved(
            list(new_build.unresolved), list(old_build.unresolved)
        )
        unresolved = head_unresolved + historical_unresolved
        selection = apply_uncertainty(selection, unresolved)

        uncertainty_doc = uncertainty.assess(
            new_snapshot=new_snapshot,
            new_graph=new_build.graph,
            build_coverage=dict(new_build.coverage),
            unresolved=head_unresolved,
            parse_errors=list(new_build.parse_errors) + list(old_build.parse_errors),
            truncated=report.truncated or change_set.truncated,
            truncation_reasons=list(report.truncation_reasons) + [change_set.truncation_reason],
            git_notes=comparison.notes,
            contract_notes=contract_notes + _yaml_contract_note(new_snapshot),
            old_graph=old_build.graph,
            change_set=change_set,
            findings=report.findings,
            old_unresolved=historical_unresolved,
        )
    finally:
        if cache is not None:
            cache.close()

    diagnostics = (
        list(old_build.diagnostics) + list(new_build.diagnostics)
        + (cache.diagnostics if cache is not None else [])
    )

    workflow_doc = [
        {
            "id": wf.id,
            "name": wf.name,
            "criticality": wf.criticality,
            "members": wf.members,
        }
        for wf in workflows
    ]

    snapshots = {"old": old_snapshot.snapshot_id, "new": new_snapshot.snapshot_id}
    document: dict[str, Any] = {
        "tool": {
            "name": "butterfly",
            "version": __version__,
            "schema_version": ANALYSIS_SCHEMA_VERSION,
            "adapter_version": uncertainty.ADAPTER_VERSION,
        },
        "comparison": comparison.to_dict(old_snapshot, new_snapshot),
        "status": uncertainty_doc["status"],
        "change_set": change_set.to_dict(),
        "impact": {
            "findings": [finding.to_dict(snapshots) for finding in report.findings],
            "summary": report.summary,
            "truncated": report.truncated,
            "truncation_reasons": report.truncation_reasons,
            "skipped_categories": report.skipped_categories,
        },
        "tests": selection.to_dict(),
        "coverage": uncertainty_doc["coverage"],
        "limitations": uncertainty_doc,
        "unresolved": unresolved[:500],
        "parse_errors": list(new_build.parse_errors),
        "diagnostics": diagnostics,
        "workflows": workflow_doc,
        "graphs": {
            "old": {"snapshot": old_snapshot.snapshot_id, "stats": old_build.graph.stats(),
                    "has_cycle": has_cycle(old_build.graph)},
            "new": {"snapshot": new_snapshot.snapshot_id, "stats": new_build.graph.stats(),
                    "has_cycle": has_cycle(new_build.graph)},
        },
        "files": dict(sorted(new_snapshot.stats.items())),
    }

    active_policy = policy if policy is not None else load_policy(root)
    document["policy"] = evaluate_policy(active_policy, document, scope=scope)

    return AnalysisResult(
        document=document,
        old_snapshot=old_snapshot,
        new_snapshot=new_snapshot,
        old_graph=old_build.graph,
        new_graph=new_build.graph,
        change_set=change_set,
        impact=report,
        selection=selection,
        policy=document["policy"],
        build_old=old_build,
        build_new=new_build,
    )


# ---------------------------------------------------------------------------
# Single-snapshot analysis (index, graph, coverage, impact --symbol)
# ---------------------------------------------------------------------------


@dataclass
class IndexResult:
    snapshot: Snapshot
    build: BuildResult


def index_repository(root: str, *, use_cache: bool = True) -> IndexResult:
    config = load_config(root)
    workflows = load_workflows(root)
    cache = FactCache(root, config_fingerprint=config.fingerprint()) if use_cache else None
    try:
        snapshot = fs_snapshot(root, config)
        build = _build(snapshot, workflows, cache)
        if cache is not None:
            cache.prune({e.rel_path for e in snapshot.analysed()})
    finally:
        if cache is not None:
            cache.close()
    return IndexResult(snapshot=snapshot, build=build)


# ---------------------------------------------------------------------------
# Counterfactual simulation
# ---------------------------------------------------------------------------


def simulate_patch(
    root: str,
    patches: Iterable[Any],
    *,
    base_rev: str | None = None,
    use_cache: bool = True,
) -> AnalysisResult:
    """Analyse a hypothetical patch without touching the working tree."""
    from .simulate import apply_patches
    from .util import decode_text

    config = load_config(root)
    workflows = load_workflows(root)
    if base_rev is not None:
        if not gitutil.is_repository(root):
            raise GitError("not a Git repository")
        base_snapshot = git_snapshot(root, base_rev, config, label=f"git:{base_rev}")
        base_graph = _build(base_snapshot, workflows, None)
    else:
        base_snapshot = fs_snapshot(root, config)
        base_graph = _build(base_snapshot, workflows, None)

    texts = {path: decode_text(data)[0] or "" for path, data in base_snapshot.files.items()}
    overrides, notes = apply_patches(texts, patches)
    overlay_bytes: dict[str, bytes | None] = {
        path: (None if value is None else value.encode("utf-8"))
        for path, value in overrides.items()
    }
    hypothetical = overlay_snapshot(base_snapshot, overlay_bytes, label="hypothetical")
    new_build = _build(hypothetical, workflows, None)

    change_set = compute_changes(base_graph.graph, new_build.graph,
                                 old_snapshot=base_snapshot, new_snapshot=hypothetical)
    contract_entities, contract_notes = contract_changes(
        base_snapshot, hypothetical, base_graph.graph, new_build.graph)
    change_set.changes.extend(contract_entities)
    for note in notes:
        change_set.notes.append(note)
    change_set.notes.extend(contract_notes)

    budget = config.traversal
    report = impact_mod.analyze(base_graph.graph, new_build.graph, change_set,
                               max_depth=budget.max_depth, max_nodes=budget.max_nodes,
                               max_findings=budget.max_findings)
    selection = select_tests(report, change_set)
    head_unres, hist_unres = _merge_unresolved(list(new_build.unresolved), list(base_graph.unresolved))
    selection = apply_uncertainty(selection, head_unres + hist_unres)
    uncertainty_doc = uncertainty.assess(
        new_snapshot=hypothetical, new_graph=new_build.graph,
        build_coverage=dict(new_build.coverage), unresolved=head_unres,
        parse_errors=list(new_build.parse_errors),
        truncated=report.truncated or change_set.truncated,
        truncation_reasons=list(report.truncation_reasons) + [change_set.truncation_reason],
        contract_notes=contract_notes,
        old_graph=base_graph.graph, change_set=change_set, findings=report.findings,
        old_unresolved=hist_unres,
    )
    snapshots = {"old": base_snapshot.snapshot_id, "new": hypothetical.snapshot_id}
    document: dict[str, Any] = {
        "tool": {"name": "butterfly", "version": __version__,
                 "schema_version": ANALYSIS_SCHEMA_VERSION,
                 "adapter_version": uncertainty.ADAPTER_VERSION},
        "comparison": {
            "mode": "simulation",
            "base_ref": base_rev or "working-tree",
            "head_ref": "hypothetical overlay",
            "notes": ["Simulation is static prediction, not execution of the proposed change."]
                     + notes,
            "old_snapshot": base_snapshot.to_summary(),
            "new_snapshot": hypothetical.to_summary(),
            "worktree_modified": False,
        },
        "status": uncertainty_doc["status"],
        "change_set": change_set.to_dict(),
        "impact": {
            "findings": [f.to_dict(snapshots) for f in report.findings],
            "summary": report.summary,
            "truncated": report.truncated,
            "truncation_reasons": report.truncation_reasons,
            "skipped_categories": report.skipped_categories,
        },
        "tests": selection.to_dict(),
        "coverage": uncertainty_doc["coverage"],
        "limitations": uncertainty_doc,
        "unresolved": list(new_build.unresolved)[:500],
        "parse_errors": list(new_build.parse_errors),
        "diagnostics": list(new_build.diagnostics),
        "workflows": [],
        "graphs": {
            "old": {"snapshot": base_snapshot.snapshot_id, "stats": base_graph.graph.stats(),
                    "has_cycle": has_cycle(base_graph.graph)},
            "new": {"snapshot": hypothetical.snapshot_id, "stats": new_build.graph.stats(),
                    "has_cycle": has_cycle(new_build.graph)},
        },
        "files": dict(sorted(hypothetical.stats.items())),
    }
    document["policy"] = evaluate_policy(load_policy(root), document)
    return AnalysisResult(
        document=document,
        old_snapshot=base_snapshot,
        new_snapshot=hypothetical,
        old_graph=base_graph.graph,
        new_graph=new_build.graph,
        change_set=change_set,
        impact=report,
        selection=selection,
        policy=document["policy"],
        build_old=base_graph,
        build_new=new_build,
    )


def simulate_removal(root: str, symbol: str, *, base_rev: str | None = None) -> AnalysisResult:
    """Hypothetically delete one entity and report the delta."""
    config = load_config(root)
    workflows = load_workflows(root)
    if base_rev is not None:
        snapshot = git_snapshot(root, base_rev, config, label=f"git:{base_rev}")
    else:
        snapshot = fs_snapshot(root, config)
    build = _build(snapshot, workflows, None)
    graph = build.graph
    matches = graph.find(symbol)
    if not matches:
        raise ConfigError(
            f"no entity matches {symbol!r}",
            hint="use 'butterfly graph --format json' to list entity identifiers",
        )
    if len(matches) > 1:
        exact = [n for n in matches if n.qualname == symbol or n.id == symbol]
        if len(exact) != 1:
            raise ConfigError(
                f"ambiguous entity query {symbol!r}",
                detail="candidates: " + ", ".join(n.id for n in matches[:8]),
            )
        node = exact[0]
    else:
        node = matches[0]

    node_data = node.to_dict()
    changes = [
        EntityChange(
            node_id=node.id,
            category="entity_removed",
            side="old",
            node_kind=node.kind.value,
            qualname=node.qualname,
            path=node.location.path if node.location else "",
            line=node.location.line if node.location else 0,
            detail="hypothetical removal (no file was modified)",
            rule_hint="simulation",
        )
    ]
    change_set = ChangeSet(
        changes=changes, file_changes=[],
        old_snapshot=snapshot.snapshot_id,
        new_snapshot=snapshot.snapshot_id + ":hypothetical",
        notes=["Hypothetical removal: the original source is untouched."],
    )
    budget = config.traversal
    report = impact_mod.analyze(graph, graph, change_set, max_depth=budget.max_depth,
                                max_nodes=budget.max_nodes, max_findings=budget.max_findings)
    selection = select_tests(report, change_set)
    selection = apply_uncertainty(selection, list(build.unresolved))
    uncertainty_doc = uncertainty.assess(
        new_snapshot=snapshot, new_graph=graph, build_coverage=dict(build.coverage),
        unresolved=list(build.unresolved), parse_errors=list(build.parse_errors),
        truncated=report.truncated,
        truncation_reasons=list(report.truncation_reasons),
    )
    snapshots = {"old": snapshot.snapshot_id, "new": change_set.new_snapshot}
    document: dict[str, Any] = {
        "tool": {"name": "butterfly", "version": __version__,
                 "schema_version": ANALYSIS_SCHEMA_VERSION,
                 "adapter_version": uncertainty.ADAPTER_VERSION},
        "comparison": {
            "mode": "simulation-removal",
            "base_ref": base_rev or "working-tree",
            "head_ref": f"hypothetical removal of {node.qualname}",
            "notes": ["Simulation is static prediction. No file was modified."],
            "removed_entity": node_data,
            "old_snapshot": snapshot.to_summary(),
            "new_snapshot": snapshot.to_summary(),
            "worktree_modified": False,
        },
        "status": uncertainty_doc["status"],
        "change_set": change_set.to_dict(),
        "impact": {
            "findings": [f.to_dict(snapshots) for f in report.findings],
            "summary": report.summary,
            "truncated": report.truncated,
            "truncation_reasons": report.truncation_reasons,
            "skipped_categories": report.skipped_categories,
        },
        "tests": selection.to_dict(),
        "coverage": uncertainty_doc["coverage"],
        "limitations": uncertainty_doc,
        "unresolved": list(build.unresolved)[:500],
        "parse_errors": list(build.parse_errors),
        "diagnostics": list(build.diagnostics),
        "workflows": [],
        "graphs": {"old": {"snapshot": snapshot.snapshot_id, "stats": graph.stats(),
                           "has_cycle": has_cycle(graph)},
                   "new": {"snapshot": change_set.new_snapshot, "stats": graph.stats(),
                           "has_cycle": has_cycle(graph)}},
        "files": dict(sorted(snapshot.stats.items())),
    }
    document["policy"] = evaluate_policy(load_policy(root), document)
    return AnalysisResult(
        document=document, old_snapshot=snapshot, new_snapshot=snapshot,
        old_graph=graph, new_graph=graph, change_set=change_set, impact=report,
        selection=selection, policy=document["policy"], build_old=build, build_new=build,
    )


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------


def analysis_path(root: str) -> str:
    return os.path.join(root, CONFIG_DIR, LAST_ANALYSIS_FILE)


def save_analysis(root: str, document: dict[str, Any]) -> str:
    path = analysis_path(root)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(document, handle, indent=2, sort_keys=True)
        handle.write("\n")
    os.replace(temporary, path)
    return path


def load_analysis(root: str) -> dict[str, Any] | None:
    path = analysis_path(root)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except (json.JSONDecodeError, OSError):
        return None
    if not isinstance(data, dict):
        return None
    return data


def index_path(root: str) -> str:
    return os.path.join(root, CONFIG_DIR, "index.json")


def save_index(root: str, graph: Graph, coverage: dict[str, Any]) -> str:
    path = index_path(root)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    payload = {
        "schema_version": ANALYSIS_SCHEMA_VERSION,
        "snapshot": graph.snapshot_id,
        "graph": graph.to_dict(),
        "coverage": coverage,
    }
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, sort_keys=True)
        handle.write("\n")
    os.replace(temporary, path)
    return path


def load_index(root: str) -> dict[str, Any] | None:
    path = index_path(root)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except (json.JSONDecodeError, OSError):
        return None
    return data if isinstance(data, dict) else None


def compare_simulations(left: AnalysisResult, right: AnalysisResult) -> dict[str, Any]:
    def affected(result: AnalysisResult) -> dict[str, dict[str, Any]]:
        return {
            finding["affected"]["node_id"]: finding
            for finding in result.document["impact"]["findings"]
        }

    left_map, right_map = affected(left), affected(right)
    return {
        "left": {
            "changes": left.document["change_set"]["counts"],
            "affected": sorted(left_map),
            "summary": left.document["impact"]["summary"],
        },
        "right": {
            "changes": right.document["change_set"]["counts"],
            "affected": sorted(right_map),
            "summary": right.document["impact"]["summary"],
        },
        "only_in_left": sorted(set(left_map) - set(right_map)),
        "only_in_right": sorted(set(right_map) - set(left_map)),
        "in_both": sorted(set(left_map) & set(right_map)),
        "note": "Both sides are static predictions for hypothetical patches; neither is a "
                "runtime observation.",
    }
