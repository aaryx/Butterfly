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
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Sequence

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
from .errors import ConfigError, GitError, UsageError
from .graph import has_cycle
from .model import Edge, EdgeKind, Graph, Node, NodeKind, make_node_id
from .policy import evaluate as evaluate_policy, load_policy
from .pyextract import FileFacts
from .resolve import BuildResult, build_graph
from .services import discover_services, load_services_file, scoped_endpoint_qualname, service_for_path
from .semdiff import ChangeSet, EntityChange, compute_changes
from .util import clamp_int, decode_text, is_within, sanitize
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
    fusion: Any = None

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

    provider.cache = cache  # type: ignore[attr-defined]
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


def contract_changes(
    old_snapshot: Snapshot,
    new_snapshot: Snapshot,
    old_graph: Graph,
    new_graph: Graph,
    *,
    services: Sequence[Any] = (),
) -> tuple[list[EntityChange], list[str]]:
    notes: list[str] = []
    old_artifacts = _openapi_artifacts(old_snapshot)
    new_artifacts = _openapi_artifacts(new_snapshot)
    active_services = list(services) if services else discover_services(new_snapshot)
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
        svc_spec = service_for_path(path, active_services) if active_services else None
        svc_name = svc_spec.name if svc_spec else ""
        for contract_change in diff_openapi(old_ops, new_ops):
            if "::" in contract_change.endpoint or not svc_name:
                ep_qual = contract_change.endpoint
            else:
                ep_method, _, ep_path = contract_change.endpoint.partition(" ")
                ep_qual = (
                    scoped_endpoint_qualname(ep_method, ep_path, service=svc_name)
                    if ep_path
                    else f"{svc_name}::{contract_change.endpoint}"
                )
            node_id = make_node_id(NodeKind.ENDPOINT, ep_qual)
            exists_in_new = node_id in new_graph.nodes
            changes.append(
                EntityChange(
                    node_id=node_id,
                    category="contract_changed" if exists_in_new else "entity_removed",
                    side="both" if exists_in_new else "old",
                    node_kind="endpoint",
                    qualname=ep_qual,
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
            old_snapshot, new_snapshot, old_build.graph, new_build.graph, services=services)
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
    from .evidence import load_evidence_store
    from .fusion import fuse_evidence

    evidence_bundles = load_evidence_store(root)
    head_sha = getattr(comparison, "head_commit", None)
    fusion_report = fuse_evidence(
        old_build.graph,
        new_build.graph,
        change_set,
        report,
        evidence_bundles,
        snapshot=new_snapshot,
        head_sha=head_sha,
        services=services,
    )

    finding_dicts = []
    for finding in report.findings:
        fdoc = finding.to_dict(snapshots)
        prov = fusion_report.finding_provenance.get(finding.impact_id)
        if prov is not None:
            fdoc["provenance"] = prov
        finding_dicts.append(fdoc)

    tests_doc = selection.to_dict()
    if fusion_report.observed_test_links:
        selected_by_path = {entry.get("path"): entry for entry in tests_doc.get("selected", [])}
        observed_tests: list[dict[str, Any]] = []
        for test_path, links in sorted(fusion_report.observed_test_links.items()):
            observed_tests.append({
                "test_file": test_path,
                "provenance": "test_coverage_observed",
                "covered_changed_files": links,
            })
            if test_path in selected_by_path:
                selected_by_path[test_path]["runtime_observed"] = True
        tests_doc["runtime_observed_tests"] = observed_tests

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
            "findings": finding_dicts,
            "summary": report.summary,
            "truncated": report.truncated,
            "truncation_reasons": report.truncation_reasons,
            "skipped_categories": report.skipped_categories,
        },
        "tests": tests_doc,
        "coverage": uncertainty_doc["coverage"],
        "limitations": uncertainty_doc,
        "unresolved": unresolved[:500],
        "parse_errors": list(new_build.parse_errors),
        "diagnostics": diagnostics,
        "workflows": workflow_doc,
        "evidence": {
            "imported_count": len(evidence_bundles),
            "active_ids": list(fusion_report.active_ids),
            "excluded_count": len(fusion_report.excluded_artifacts),
        },
        "fusion": fusion_report.to_dict(),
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
        fusion=fusion_report,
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
    services = load_services_file(root)
    cache = FactCache(root, config_fingerprint=config.fingerprint()) if use_cache else None
    try:
        snapshot = fs_snapshot(root, config)
        build = _build(snapshot, workflows, cache, services)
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
    services = load_services_file(root)
    if base_rev is not None:
        if not gitutil.is_repository(root):
            raise GitError("not a Git repository")
        base_snapshot = git_snapshot(root, base_rev, config, label=f"git:{base_rev}")
        base_graph = _build(base_snapshot, workflows, None, services)
    else:
        base_snapshot = fs_snapshot(root, config)
        base_graph = _build(base_snapshot, workflows, None, services)

    texts = {path: decode_text(data)[0] or "" for path, data in base_snapshot.files.items()}
    overrides, notes = apply_patches(texts, patches)
    overlay_bytes: dict[str, bytes | None] = {
        path: (None if value is None else value.encode("utf-8"))
        for path, value in overrides.items()
    }
    hypothetical = overlay_snapshot(base_snapshot, overlay_bytes, label="hypothetical")
    new_build = _build(hypothetical, workflows, None, services)

    change_set = compute_changes(base_graph.graph, new_build.graph,
                                 old_snapshot=base_snapshot, new_snapshot=hypothetical)
    contract_entities, contract_notes = contract_changes(
        base_snapshot, hypothetical, base_graph.graph, new_build.graph, services=services)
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
        "workflows": [
            {
                "id": wf.id,
                "name": wf.name,
                "criticality": wf.criticality,
                "members": wf.members,
            }
            for wf in workflows
        ],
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
    services = load_services_file(root)
    if base_rev is not None:
        snapshot = git_snapshot(root, base_rev, config, label=f"git:{base_rev}")
    else:
        snapshot = fs_snapshot(root, config)
    build = _build(snapshot, workflows, None, services)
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


_SECRET_ASSIGN_RE = re.compile(
    r"(?i)(\b(?:api_?key|secret|token|password|passwd|private_?key|access_?key|auth_?token"
    r"|client_?secret|signing_?key)\b\s*[:=]\s*)([\"'])([^\"']{4,})\2"
)
_SECRET_BEARER_RE = re.compile(r"(?i)(authorization\s*[:=]\s*[\"']?bearer\s+)([^\s\"']+)")
_SECRET_TOKEN_RE = re.compile(r"\b(ghp_[A-Za-z0-9]{16,}|sk-[A-Za-z0-9]{16,}|xox[baprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16})\b")
_SECRET_PEM_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")


def redact_secrets(text: str) -> str:
    """Scrub likely credentials and key material before emitting source context."""
    scrubbed = _SECRET_ASSIGN_RE.sub(r"\1\2[REDACTED]\2", text)
    scrubbed = _SECRET_BEARER_RE.sub(r"\1[REDACTED]", scrubbed)
    scrubbed = _SECRET_TOKEN_RE.sub("[REDACTED]", scrubbed)
    if _SECRET_PEM_RE.search(scrubbed):
        return "[REDACTED PRIVATE KEY MATERIAL]"
    return scrubbed


def _finding_key(finding: dict[str, Any]) -> tuple[str, str, str, str]:
    change = finding.get("change") or {}
    affected = finding.get("affected") or {}
    return (
        str(change.get("node_id", "")),
        str(affected.get("node_id", "")),
        str(finding.get("consequence", "")),
        str(finding.get("rule", "")),
    )


def _finding_brief(finding: dict[str, Any]) -> dict[str, Any]:
    change = finding.get("change") or {}
    affected = finding.get("affected") or {}
    return {
        "impact_id": finding.get("impact_id"),
        "change_node": change.get("node_id"),
        "affected_node": affected.get("node_id"),
        "consequence": finding.get("consequence"),
        "severity": finding.get("severity"),
        "rule": finding.get("rule"),
        "failure_mode": finding.get("failure_mode"),
    }


def _limitation_metrics(result: AnalysisResult) -> tuple[str, int, int, set[str]]:
    limitations = result.document.get("limitations") or {}
    items = limitations.get("items") or []
    codes = {
        str(item.get("code"))
        for item in items
        if item.get("code") and item.get("severity") == "blocking"
    }
    blocking_count = int(limitations.get("blocking_count", len(codes)))
    unresolved_summary = limitations.get("unresolved") or {}
    unresolved_blocking = int(
        unresolved_summary.get(
            "blocking",
            sum(1 for item in result.document.get("unresolved", []) if item.get("blocking", True)),
        )
    )
    return (
        str(result.document.get("status", "UNKNOWN")),
        blocking_count,
        unresolved_blocking,
        codes,
    )


def _impacted_workflows(document: dict[str, Any]) -> list[str]:
    affected_nodes = {
        str((f.get("affected") or {}).get("node_id", ""))
        for f in document.get("impact", {}).get("findings", [])
    } | {
        str((f.get("change") or {}).get("node_id", ""))
        for f in document.get("impact", {}).get("findings", [])
    } | {
        str(c.get("node_id", ""))
        for c in document.get("change_set", {}).get("changes", [])
    }
    names: set[str] = set()
    for finding in document.get("impact", {}).get("findings", []):
        affected = finding.get("affected") or {}
        if affected.get("kind") == "workflow" or finding.get("consequence") == "workflow_impact":
            name = affected.get("qualname") or affected.get("node_id")
            if name:
                names.add(str(name))
    for wf in document.get("workflows", []):
        wf_id = str(wf.get("id", ""))
        members = {str(m) for m in wf.get("members", [])}
        if wf_id in affected_nodes or (members & affected_nodes):
            names.add(str(wf.get("name") or wf_id))
    return sorted(names)


def compare_simulations(left: AnalysisResult, right: AnalysisResult) -> dict[str, Any]:
    """Compare two static patch simulations cleanly without conflating size with safety."""

    def affected(result: AnalysisResult) -> dict[str, dict[str, Any]]:
        return {
            finding["affected"]["node_id"]: finding
            for finding in result.document["impact"]["findings"]
        }

    def by_consequence(result: AnalysisResult) -> dict[tuple[str, str, str, str], dict[str, Any]]:
        mapping: dict[tuple[str, str, str, str], dict[str, Any]] = {}
        for finding in result.document["impact"]["findings"]:
            mapping.setdefault(_finding_key(finding), finding)
        return mapping

    left_map, right_map = affected(left), affected(right)
    left_cons, right_cons = by_consequence(left), by_consequence(right)
    left_keys, right_keys = set(left_cons), set(right_cons)

    new_consequences = [
        _finding_brief(right_cons[key]) for key in sorted(right_keys - left_keys)
    ]
    removed_consequences = [
        _finding_brief(left_cons[key]) for key in sorted(left_keys - right_keys)
    ]
    shared_consequences = [
        {
            **_finding_brief(right_cons[key]),
            "left_severity": left_cons[key].get("severity"),
            "right_severity": right_cons[key].get("severity"),
            "severity_changed": left_cons[key].get("severity") != right_cons[key].get("severity"),
        }
        for key in sorted(left_keys & right_keys)
    ]

    severities = ("high", "medium", "low", "info", "unknown")
    left_sev = {s: 0 for s in severities}
    right_sev = {s: 0 for s in severities}
    for finding in left.document["impact"]["findings"]:
        sev = str(finding.get("severity", "unknown"))
        left_sev[sev] = left_sev.get(sev, 0) + 1
    for finding in right.document["impact"]["findings"]:
        sev = str(finding.get("severity", "unknown"))
        right_sev[sev] = right_sev.get(sev, 0) + 1
    severity_deltas = {
        sev: {"left": left_sev[sev], "right": right_sev[sev], "delta": right_sev[sev] - left_sev[sev]}
        for sev in severities
    }

    l_status, l_block, l_unres_block, l_codes = _limitation_metrics(left)
    r_status, r_block, r_unres_block, r_codes = _limitation_metrics(right)
    uncertainty_delta = {
        "left_status": l_status,
        "right_status": r_status,
        "left_blocking_count": l_block,
        "right_blocking_count": r_block,
        "blocking_delta": r_block - l_block,
        "left_unresolved_blocking": l_unres_block,
        "right_unresolved_blocking": r_unres_block,
        "unresolved_blocking_delta": r_unres_block - l_unres_block,
        "added_limitation_codes": sorted(r_codes - l_codes),
        "removed_limitation_codes": sorted(l_codes - r_codes),
    }

    l_wf = set(_impacted_workflows(left.document))
    r_wf = set(_impacted_workflows(right.document))
    workflow_delta = {
        "left_impacted": sorted(l_wf),
        "right_impacted": sorted(r_wf),
        "newly_impacted": sorted(r_wf - l_wf),
        "no_longer_impacted": sorted(l_wf - r_wf),
    }

    l_aff = int(left.document["impact"]["summary"].get("affected_entities", len(left_map)))
    r_aff = int(right.document["impact"]["summary"].get("affected_entities", len(right_map)))
    smaller_not_safer_warning: str | None = None
    if r_aff < l_aff and (r_unres_block > l_unres_block or r_block > l_block):
        smaller_not_safer_warning = (
            f"Right patch affects fewer entities ({r_aff} vs {l_aff}) but introduces more "
            f"blocking uncertainty (unresolved blocking {r_unres_block} vs {l_unres_block}); "
            "a smaller predicted blast radius is not evidence of safety."
        )
    elif l_aff < r_aff and (l_unres_block > r_unres_block or l_block > r_block):
        smaller_not_safer_warning = (
            f"Left patch affects fewer entities ({l_aff} vs {r_aff}) but introduces more "
            f"blocking uncertainty (unresolved blocking {l_unres_block} vs {r_unres_block}); "
            "a smaller predicted blast radius is not evidence of safety."
        )

    return {
        "left": {
            "changes": left.document["change_set"]["counts"],
            "affected": sorted(left_map),
            "summary": left.document["impact"]["summary"],
            "status": l_status,
            "unresolved_blocking": l_unres_block,
        },
        "right": {
            "changes": right.document["change_set"]["counts"],
            "affected": sorted(right_map),
            "summary": right.document["impact"]["summary"],
            "status": r_status,
            "unresolved_blocking": r_unres_block,
        },
        "only_in_left": sorted(set(left_map) - set(right_map)),
        "only_in_right": sorted(set(right_map) - set(left_map)),
        "in_both": sorted(set(left_map) & set(right_map)),
        "new_consequences": new_consequences,
        "removed_consequences": removed_consequences,
        "shared_consequences": shared_consequences,
        "severity_deltas": severity_deltas,
        "uncertainty_delta": uncertainty_delta,
        "workflow_delta": workflow_delta,
        "smaller_not_safer_warning": smaller_not_safer_warning,
        "note": "Both sides are static predictions for hypothetical patches; neither is a "
                "runtime observation.",
    }


def _read_bounded_snippet(
    root: str, rel_path: str, line_no: int, *, context: int
) -> dict[str, Any] | None:
    if not rel_path or line_no <= 0:
        return None
    norm = rel_path.replace("/", os.sep)
    candidate = os.path.join(root, norm)
    if not is_within(root, candidate) or not os.path.isfile(candidate):
        return None
    try:
        with open(candidate, "rb") as handle:
            raw = handle.read(512 * 1024)
    except OSError:
        return None
    text, _, _ = decode_text(raw)
    if text is None:
        return None
    all_lines = text.splitlines()
    start = max(1, line_no - context)
    end = min(len(all_lines), line_no + context)
    snippet_lines = [
        {"line": idx, "text": sanitize(redact_secrets(all_lines[idx - 1]), 220)}
        for idx in range(start, end + 1)
    ]
    return {
        "path": rel_path,
        "target_line": line_no,
        "start_line": start,
        "end_line": end,
        "lines": snippet_lines,
    }


def build_evidence_slice(
    root: str,
    impact_id: str,
    *,
    include_source: bool = False,
    context_lines: int = 4,
) -> dict[str, Any]:
    """Build a bounded, deterministic, secret-safe evidence slice for one saved finding."""
    document = load_analysis(root)
    if document is None:
        raise UsageError(
            "no stored analysis",
            hint="run 'butterfly analyze' first (results are stored in .butterfly/last-analysis.json)",
        )
    findings = document.get("impact", {}).get("findings", [])
    match = next((item for item in findings if item.get("impact_id") == impact_id), None)
    if match is None:
        raise UsageError(
            f"no finding with id {impact_id}",
            hint="ids are printed by 'butterfly analyze' and are stable for identical inputs",
        )

    change = dict(match.get("change") or {})
    affected = dict(match.get("affected") or {})
    evidence = dict(match.get("evidence") or {})
    evidence_path = list(evidence.get("path") or [])

    node_ids: set[str] = set()
    for cand in (change.get("node_id"), affected.get("node_id")):
        if cand:
            node_ids.add(str(cand))
    path_locs: list[tuple[str, int]] = []
    for loc_holder in (change, affected):
        loc = loc_holder.get("location") or {}
        if loc.get("path"):
            path_locs.append((str(loc["path"]), int(loc.get("line") or 0)))
    for step in evidence_path:
        if step.get("from"):
            node_ids.add(str(step["from"]))
        if step.get("to"):
            node_ids.add(str(step["to"]))
        loc = step.get("location") or {}
        if loc.get("path"):
            path_locs.append((str(loc["path"]), int(loc.get("line") or 0)))

    paths = sorted({p for p, _ in path_locs if p})
    all_unresolved = [u for u in document.get("unresolved", []) if u.get("blocking", True)]
    slice_unresolved = [
        u for u in all_unresolved
        if str(u.get("scope", "")) in node_ids or str(u.get("path", "")) in paths
    ]
    slice_unresolved.sort(
        key=lambda item: (
            str(item.get("path", "")),
            int(item.get("line") or 0),
            str(item.get("category", "")),
            str(item.get("target", "")),
        )
    )

    affected_workflows = [
        {
            "id": wf.get("id"),
            "name": wf.get("name"),
            "criticality": wf.get("criticality"),
        }
        for wf in document.get("workflows", [])
        if str(wf.get("id", "")) in node_ids or (set(wf.get("members", [])) & node_ids)
    ]

    selected_tests = document.get("tests", {}).get("selected", [])
    relevant_tests = [
        item for item in selected_tests
        if str(item.get("reason", "")) and any(nid in str(item.get("reason", "")) for nid in node_ids)
    ]
    if not relevant_tests:
        relevant_tests = [
            item for item in selected_tests
            if str(item.get("via", "")) in node_ids or str(item.get("target", "")) in node_ids
        ]

    clamped_context = clamp_int(context_lines, default=4, minimum=0, maximum=12)
    snippets: list[dict[str, Any]] = []
    if include_source:
        seen_locs: set[tuple[str, int]] = set()
        for rel_path, line_no in sorted(path_locs):
            if (rel_path, line_no) in seen_locs or line_no <= 0:
                continue
            seen_locs.add((rel_path, line_no))
            snippet = _read_bounded_snippet(root, rel_path, line_no, context=clamped_context)
            if snippet is not None:
                snippets.append(snippet)
            if len(snippets) >= 10:
                break

    return {
        "tool": document.get("tool"),
        "impact_id": impact_id,
        "analysis_status": document.get("status", "UNKNOWN"),
        "consequence": match.get("consequence"),
        "severity": match.get("severity"),
        "confidence": match.get("confidence"),
        "rule": match.get("rule"),
        "depth": match.get("depth"),
        "failure_mode": match.get("failure_mode"),
        "failure_note": match.get("failure_note"),
        "change": change,
        "affected": affected,
        "evidence_path": evidence_path,
        "node_ids": sorted(node_ids),
        "paths": paths,
        "blocking_unresolved": slice_unresolved[:25],
        "unresolved_in_slice_count": len(slice_unresolved),
        "repo_blocking_unresolved_count": len(all_unresolved),
        "affected_workflows": affected_workflows,
        "relevant_tests": relevant_tests[:20],
        "source_included": bool(include_source),
        "context_lines": clamped_context if include_source else 0,
        "source_snippets": snippets,
        "snapshots": evidence.get("snapshots") or {},
        "note": (
            "Bounded static evidence slice from saved analysis; external transmission is never "
            "performed and source snippets omit secrets."
        ),
    }
