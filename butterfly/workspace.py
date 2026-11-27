"""Multi-repository workspace federation and distributed change intelligence.

A workspace manifest (``.butterfly-workspace.json`` or ``.butterfly/workspace.json``)
connects multiple independent repositories without flattening or merging their
snapshots blindly:

* Each member repository produces an independent snapshot & fact graph using its
  own ``FactCache`` (preserving ``incremental == full rebuild``).
* All local repository entities receive workspace-scoped identities
  (``<repo_id>::<qualname>``) so identically named modules/symbols across
  repositories can never collide.
* Cross-repository edges are created ONLY from explicit contracts:
  OpenAPI/HTTP route bridges (with service/base_url disambiguation), shared event
  topics, statically declared package manifests (``package.json`` /
  ``pyproject.toml``), explicit ``contracts`` entries, and non-stale runtime
  service telemetry.
* Missing or invalid required repositories degrade workspace status to
  ``PARTIAL`` (which never passes ``--strict``).
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any

from . import __version__, gitutil
from .config import CONFIG_DIR, Config, load_config
from .engine import _build, contract_changes, load_services_file, load_workflows, select_snapshots
from .errors import ConfigError
from .evidence import load_evidence_store
from .fusion import fuse_evidence
from .graph import has_cycle
from .impact import ImpactReport, analyze as analyze_impact
from .model import (
    Confidence,
    Edge,
    EdgeKind,
    Graph,
    Location,
    Node,
    NodeKind,
    Resolution,
    make_node_id,
)
from .semdiff import ChangeSet, EntityChange, FileChange, compute_changes
from .services import ServiceSpec, match_target_service_from_url, scoped_endpoint_qualname
from .source import Snapshot
from .store import FactCache
from .testimpact import apply_uncertainty, select as select_tests
from .util import is_within, sanitize, stable_digest, to_posix

WORKSPACE_MANIFEST_FILES = (".butterfly-workspace.json", os.path.join(CONFIG_DIR, "workspace.json"))
WORKSPACE_SCHEMA_VERSION = 1

_ALLOWED_TOP_KEYS = {"schema_version", "name", "repositories", "contracts"}
_ALLOWED_REPO_KEYS = {"id", "path", "role", "service", "required", "base_urls", "depends_on"}
_ALLOWED_ROLES = {"service", "library", "frontend", "gateway", "worker", "infra"}
_ALLOWED_CONTRACT_KEYS = {"provider", "consumer", "protocol", "target"}
_REPO_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


@dataclass(frozen=True)
class WorkspaceRepoSpec:
    repo_id: str
    rel_path: str
    abs_path: str
    role: str = "service"
    service: str = ""
    required: bool = True
    base_urls: tuple[str, ...] = ()
    depends_on: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.repo_id,
            "path": self.rel_path,
            "role": self.role,
            "service": self.service or self.repo_id,
            "required": self.required,
            "base_urls": list(self.base_urls),
            "depends_on": list(self.depends_on),
        }


@dataclass(frozen=True)
class WorkspaceContractSpec:
    provider: str
    consumer: str
    protocol: str
    target: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "consumer": self.consumer,
            "protocol": self.protocol,
            "target": self.target,
        }


@dataclass
class WorkspaceManifest:
    schema_version: int
    name: str
    root: str
    manifest_path: str
    repositories: list[WorkspaceRepoSpec] = field(default_factory=list)
    contracts: list[WorkspaceContractSpec] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "name": self.name,
            "manifest": to_posix(os.path.relpath(self.manifest_path, self.root)),
            "repositories": [r.to_dict() for r in self.repositories],
            "contracts": [c.to_dict() for c in self.contracts],
        }


def find_workspace_manifest(root: str, manifest_path: str | None = None) -> str:
    root_abs = os.path.abspath(root)
    if manifest_path:
        candidate = manifest_path if os.path.isabs(manifest_path) else os.path.join(root_abs, manifest_path)
        candidate = os.path.abspath(candidate)
        if not is_within(root_abs, candidate):
            raise ConfigError("workspace manifest path escapes workspace root")
        if not os.path.exists(candidate):
            raise ConfigError(f"workspace manifest not found: {manifest_path}")
        return candidate
    for rel in WORKSPACE_MANIFEST_FILES:
        candidate = os.path.join(root_abs, rel)
        if os.path.exists(candidate):
            return candidate
    raise ConfigError(
        "no workspace manifest found (.butterfly-workspace.json or .butterfly/workspace.json)",
        hint="run 'butterfly workspace init' to create one",
    )


def parse_workspace_manifest(data: Any, root: str, manifest_path: str) -> WorkspaceManifest:
    root_abs = os.path.abspath(root)
    if not isinstance(data, dict):
        raise ConfigError("workspace manifest must be a JSON object")
    unknown = sorted(set(data) - _ALLOWED_TOP_KEYS)
    if unknown:
        raise ConfigError(f"unknown workspace manifest keys: {', '.join(unknown)}")
    sv = data.get("schema_version", 1)
    if sv != WORKSPACE_SCHEMA_VERSION:
        raise ConfigError(f"unsupported workspace schema_version {sv!r} (expected 1)")
    name = sanitize(str(data.get("name") or os.path.basename(root_abs) or "workspace"), 120)
    raw_repos = data.get("repositories")
    if not isinstance(raw_repos, list) or not raw_repos:
        raise ConfigError("workspace manifest requires a non-empty 'repositories' list")

    repos: list[WorkspaceRepoSpec] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_repos):
        if not isinstance(item, dict):
            raise ConfigError(f"workspace repository entry #{idx} must be an object")
        u_repo = sorted(set(item) - _ALLOWED_REPO_KEYS)
        if u_repo:
            raise ConfigError(f"unknown repository keys in entry #{idx}: {', '.join(u_repo)}")
        rid = str(item.get("id") or "").strip()
        if not rid or not _REPO_ID_RE.match(rid):
            raise ConfigError(
                f"invalid repository id {rid!r} (allowed: letters, digits, ., _, -)"
            )
        if rid in seen_ids:
            raise ConfigError(f"duplicate workspace repository id: {rid}")
        seen_ids.add(rid)

        raw_path = str(item.get("path") or "").strip()
        if not raw_path:
            raise ConfigError(f"workspace repository '{rid}' is missing 'path'")
        norm_rel = raw_path.replace("\\", "/")
        if os.path.isabs(raw_path) or norm_rel.startswith("/") or (len(norm_rel) >= 2 and norm_rel[1] == ":"):
            raise ConfigError(f"workspace repository '{rid}' path must be relative to workspace root")
        abs_repo = os.path.abspath(os.path.join(root_abs, norm_rel))
        real_root = os.path.realpath(root_abs)
        real_repo = os.path.realpath(abs_repo)
        if not is_within(root_abs, abs_repo) or not is_within(real_root, real_repo):
            raise ConfigError(f"workspace repository '{rid}' path escapes workspace root: {raw_path}")

        role = str(item.get("role") or "service")
        if role not in _ALLOWED_ROLES:
            raise ConfigError(f"workspace repository '{rid}' invalid role {role!r}")
        service = sanitize(str(item.get("service") or rid), 80)
        required = bool(item.get("required", True))
        base_urls = tuple(sanitize(str(u), 200) for u in (item.get("base_urls") or []) if str(u).strip())
        depends_on = tuple(str(d).strip() for d in (item.get("depends_on") or []) if str(d).strip())
        repos.append(
            WorkspaceRepoSpec(
                repo_id=rid,
                rel_path=to_posix(os.path.relpath(abs_repo, root_abs)),
                abs_path=abs_repo,
                role=role,
                service=service,
                required=required,
                base_urls=base_urls,
                depends_on=depends_on,
            )
        )

    for r in repos:
        for dep in r.depends_on:
            if dep not in seen_ids:
                raise ConfigError(f"workspace repository '{r.repo_id}' references unknown dependency '{dep}'")
            if dep == r.repo_id:
                raise ConfigError(f"workspace repository '{r.repo_id}' cannot depend on itself")

    contracts: list[WorkspaceContractSpec] = []
    for idx, c in enumerate(data.get("contracts") or []):
        if not isinstance(c, dict):
            raise ConfigError(f"workspace contract #{idx} must be an object")
        u_c = sorted(set(c) - _ALLOWED_CONTRACT_KEYS)
        if u_c:
            raise ConfigError(f"unknown workspace contract keys #{idx}: {', '.join(u_c)}")
        provider = str(c.get("provider") or "").strip()
        consumer = str(c.get("consumer") or "").strip()
        protocol = str(c.get("protocol") or "http").strip()
        target = sanitize(str(c.get("target") or "").strip(), 200)
        if provider not in seen_ids or consumer not in seen_ids:
            raise ConfigError(f"workspace contract #{idx} references unknown repository id")
        if not target:
            raise ConfigError(f"workspace contract #{idx} is missing 'target'")
        contracts.append(
            WorkspaceContractSpec(provider=provider, consumer=consumer, protocol=protocol, target=target)
        )

    repos.sort(key=lambda r: r.repo_id)
    return WorkspaceManifest(
        schema_version=WORKSPACE_SCHEMA_VERSION,
        name=name,
        root=root_abs,
        manifest_path=os.path.abspath(manifest_path),
        repositories=repos,
        contracts=contracts,
    )


def load_workspace_manifest(root: str, manifest_path: str | None = None) -> WorkspaceManifest:
    path = find_workspace_manifest(root, manifest_path=manifest_path)
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"workspace manifest is not valid JSON (line {exc.lineno})") from exc
    except OSError as exc:
        raise ConfigError(f"cannot read workspace manifest: {exc.strerror}") from exc
    return parse_workspace_manifest(data, root, path)


def write_workspace_manifest(root: str, repo_dirs: list[str] | None = None, *, overwrite: bool = False) -> str:
    root_abs = os.path.abspath(root)
    target = os.path.join(root_abs, ".butterfly-workspace.json")
    if os.path.exists(target) and not overwrite:
        return target
    entries: list[dict[str, Any]] = []
    if repo_dirs:
        for raw in repo_dirs:
            norm = raw.replace("\\", "/").strip("/")
            rid = re.sub(r"[^A-Za-z0-9._-]+", "-", os.path.basename(norm) or "repo").strip("-") or "repo"
            entries.append({"id": rid, "path": norm, "role": "service", "required": True})
    else:
        for child in sorted(os.listdir(root_abs)):
            if child.startswith("."):
                continue
            full = os.path.join(root_abs, child)
            if os.path.isdir(full) and os.path.exists(os.path.join(full, ".git")):
                entries.append({"id": child, "path": child, "role": "service", "required": True})
    if not entries:
        entries.append({"id": "service-a", "path": "service-a", "role": "service", "required": True})
    payload = {
        "schema_version": WORKSPACE_SCHEMA_VERSION,
        "name": os.path.basename(root_abs) or "workspace",
        "repositories": entries,
        "contracts": [],
    }
    with open(target, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return target


def _repo_package_names(snapshot: Snapshot) -> set[str]:
    """Extract declared Python/JS package names from a repo snapshot without executing code."""
    names: set[str] = set()
    for rel, raw in snapshot.files.items():
        base = os.path.basename(rel)
        if base == "package.json":
            try:
                data = json.loads(raw.decode("utf-8-sig"))
                if isinstance(data, dict) and isinstance(data.get("name"), str):
                    nm = data["name"].strip()
                    if nm:
                        names.add(nm)
            except (UnicodeDecodeError, json.JSONDecodeError):
                pass
        elif base == "pyproject.toml":
            try:
                text = raw.decode("utf-8-sig")
                m = re.search(r'(?m)^\s*name\s*=\s*["\']([A-Za-z0-9_.\-]+)["\']', text)
                if m:
                    pkg = m.group(1).strip()
                    names.add(pkg)
                    names.add(pkg.replace("-", "_"))
            except UnicodeDecodeError:
                pass
    return names


def _scoped_location(repo_id: str, loc: Location | None) -> Location | None:
    if loc is None:
        return None
    clean_p = f"{repo_id}/{loc.path}" if loc.path else ""
    return Location(path=clean_p, line=loc.line, end_line=loc.end_line)


def _merge_repo_into_workspace(
    fed: Graph,
    local_graph: Graph,
    spec: WorkspaceRepoSpec,
    pkg_names: set[str],
    *,
    ep_providers: dict[str, list[tuple[str, str]]],
    ep_consumers: list[tuple[str, str, Node, Edge]],
    event_nodes: dict[str, str],
    ext_consumers: list[tuple[str, str, str, Edge]],
    repo_modules_by_name: dict[str, tuple[str, str]],
) -> dict[str, str]:
    """Lift one repo's graph into the federated graph and record global bridge candidates."""
    id_map: dict[str, str] = {}
    for old_id in sorted(local_graph.nodes):
        node = local_graph.nodes[old_id]
        if node.kind is NodeKind.EVENT:
            # Shared event topics merge cleanly in workspace event namespace.
            ws_id = make_node_id(NodeKind.EVENT, node.qualname)
            ws_qn = node.qualname
            event_nodes.setdefault(node.qualname, ws_id)
        else:
            ws_qn = f"{spec.repo_id}::{node.qualname}"
            ws_id = make_node_id(node.kind, ws_qn)
        id_map[old_id] = ws_id
        meta = dict(node.meta)
        meta["repo_id"] = spec.repo_id
        meta.setdefault("service", spec.service or spec.repo_id)
        meta["local_qualname"] = node.qualname
        fed.add_node(
            Node(
                id=ws_id,
                kind=node.kind,
                qualname=ws_qn,
                name=node.name,
                location=_scoped_location(spec.repo_id, node.location),
                meta=meta,
            )
        )
        if node.kind is NodeKind.MODULE:
            # Map module basename/package match cleanly for explicit package imports
            short = node.qualname.split(".", 1)[0]
            if short in pkg_names or node.qualname in pkg_names:
                repo_modules_by_name.setdefault(node.qualname, (spec.repo_id, ws_id))
            repo_modules_by_name.setdefault(f"{spec.repo_id}:{node.qualname}", (spec.repo_id, ws_id))

    for eid in sorted(local_graph.edges):
        edge = local_graph.edges[eid]
        src_ws = id_map.get(edge.src)
        dst_ws = id_map.get(edge.dst)
        if src_ws is None or dst_ws is None:
            continue
        dst_node = local_graph.nodes.get(edge.dst)
        src_node = local_graph.nodes.get(edge.src)
        meta = dict(edge.meta)
        meta["repo_id"] = spec.repo_id
        fed.add_edge(
            Edge(
                src=src_ws,
                dst=dst_ws,
                kind=edge.kind,
                method=edge.method,
                resolution=edge.resolution,
                confidence=edge.confidence,
                location=_scoped_location(spec.repo_id, edge.location),
                note=edge.note,
                meta=meta,
            )
        )
        if edge.kind is EdgeKind.EXPOSES_API and dst_node is not None:
            key = _normalize_endpoint_signature(dst_node.qualname)
            if key:
                ep_providers.setdefault(key, []).append((spec.repo_id, dst_ws))
        elif edge.kind is EdgeKind.CONSUMES_API and dst_node is not None and src_node is not None:
            ep_consumers.append((spec.repo_id, src_ws, dst_node, edge))
        elif edge.kind is EdgeKind.IMPORTS and dst_node is not None and dst_node.kind is NodeKind.EXTERNAL:
            ext_consumers.append((spec.repo_id, src_ws, dst_node.qualname, edge))

    return id_map


def _normalize_endpoint_signature(qualname: str) -> str:
    """Extract canonical ``METHOD /path`` from scoped or unscoped endpoint qualname."""
    raw = qualname.split("::", 1)[-1].strip()
    if " " not in raw:
        return ""
    method, path = raw.split(" ", 1)
    clean_path = ("/" + path.lstrip("/")).rstrip("/") or "/"
    return f"{method.upper()} {clean_path}"


def _wire_cross_repo_bridges(
    fed: Graph,
    manifest: WorkspaceManifest,
    pkg_map: dict[str, set[str]],
    ep_providers: dict[str, list[tuple[str, str]]],
    ep_consumers: list[tuple[str, str, Node, Edge]],
    unmatched_http: list[tuple[str, str, dict[str, Any]]],
    ext_consumers: list[tuple[str, str, str, Edge]],
    repo_modules_by_name: dict[str, tuple[str, str]],
    unresolved: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], set[tuple[str, str, int]]]:
    """Create explicit typed cross-repo bridge edges and surface ambiguity honestly."""
    bridges: list[dict[str, Any]] = []
    resolved_http_sites: set[tuple[str, str, int]] = set()
    services = [
        ServiceSpec(
            name=r.service or r.repo_id,
            roots=(r.rel_path,),
            base_urls=r.base_urls,
        )
        for r in manifest.repositories
    ]
    repo_by_service = {(r.service or r.repo_id): r.repo_id for r in manifest.repositories}

    def _link_http(
        cons_repo: str,
        cons_src_ws: str,
        ep_sig: str,
        explicit_svc: str,
        url_str: str,
        loc: Location | None,
        orig_path: str,
        orig_line: int,
    ) -> None:
        if not ep_sig:
            return
        url_svc, stripped = match_target_service_from_url(url_str, services) if url_str else ("", "")
        method_part, _, _ = ep_sig.partition(" ")
        cand_sigs = [ep_sig]
        if url_svc and stripped and stripped != ep_sig.partition(" ")[2]:
            cand_sigs.insert(0, f"{method_part} {stripped}")
        candidates: list[tuple[str, str]] = []
        for sig_try in cand_sigs:
            candidates = [
                (prov_repo, prov_ep_ws)
                for prov_repo, prov_ep_ws in ep_providers.get(sig_try, [])
                if prov_repo != cons_repo
            ]
            if candidates:
                ep_sig = sig_try
                break
        if not candidates:
            return
        chosen: tuple[str, str] | None = None
        svc_hint = explicit_svc or url_svc
        if svc_hint and svc_hint in repo_by_service:
            target_repo = repo_by_service[svc_hint]
            matched = [c for c in candidates if c[0] == target_repo]
            if len(matched) == 1:
                chosen = matched[0]
        if chosen is None and len(candidates) == 1:
            chosen = candidates[0]
        if chosen is not None:
            prov_repo, prov_ep_ws = chosen
            fed.add_edge(
                Edge(
                    src=cons_src_ws,
                    dst=prov_ep_ws,
                    kind=EdgeKind.CONSUMES_API,
                    method="workspace_endpoint_bridge",
                    resolution=Resolution.RESOLVED,
                    confidence=Confidence.DECLARED if svc_hint else Confidence.HEURISTIC,
                    location=_scoped_location(cons_repo, loc),
                    meta={"bridge": "http_endpoint", "consumer_repo": cons_repo, "provider_repo": prov_repo},
                )
            )
            resolved_http_sites.add((cons_repo, orig_path, orig_line))
            bridges.append({
                "kind": "http_endpoint",
                "consumer_repo": cons_repo,
                "provider_repo": prov_repo,
                "target": ep_sig,
                "provenance": "contract_derived",
            })
        elif len(candidates) > 1:
            unresolved.append({
                "category": "ambiguous_cross_repo_endpoint",
                "blocking": True,
                "path": f"{cons_repo}/{orig_path}" if orig_path else cons_repo,
                "line": orig_line,
                "expression": ep_sig,
                "reason": "endpoint exposed by multiple workspace repositories without disambiguating service host",
                "candidates": sorted({c[0] for c in candidates}),
            })

    # 1a. Existing CONSUMES_API edges across repos
    for cons_repo, cons_src_ws, ep_node, edge in sorted(ep_consumers, key=lambda x: (x[0], x[1], x[2].qualname)):
        raw_qn = ep_node.qualname
        explicit_svc = raw_qn.split("::", 1)[0].split("@", 1)[0] if "::" in raw_qn else ""
        ep_sig = _normalize_endpoint_signature(raw_qn)
        orig_path = edge.location.path if edge.location else ""
        orig_line = edge.location.line if edge.location else 0
        _link_http(
            cons_repo,
            cons_src_ws,
            ep_sig,
            explicit_svc,
            str(edge.meta.get("url") or ""),
            edge.location,
            orig_path,
            orig_line,
        )

    # 1b. Unmatched HTTP consumers deferred from per-repo resolution (Python requests / TS fetch)
    for cons_repo, cons_src_ws, item in sorted(
        unmatched_http, key=lambda x: (x[0], x[1], x[2].get("line", 0))
    ):
        ep_sig = f"{str(item.get('method') or 'GET').upper()} {item.get('raw_path') or '/'}"
        orig_path = str(item.get("path") or "")
        orig_line = int(item.get("line") or 0)
        _link_http(
            cons_repo,
            cons_src_ws,
            ep_sig,
            "",
            str(item.get("url") or ""),
            Location(orig_path, orig_line) if orig_path else None,
            orig_path,
            orig_line,
        )

    # 2. Declared package / SDK bridges (consumer imports producer's declared package name)
    pkg_owners: dict[str, list[str]] = {}
    for rid, names in pkg_map.items():
        for nm in names:
            pkg_owners.setdefault(nm, []).append(rid)

    for cons_repo, cons_src_ws, ext_qn, edge in sorted(ext_consumers, key=lambda x: (x[0], x[1], x[2])):
        root_pkg = ext_qn.split(".", 1)[0].split("/", 1)[0]
        owners = [rid for rid in pkg_owners.get(ext_qn, []) + pkg_owners.get(root_pkg, []) if rid != cons_repo]
        owners = sorted(set(owners))
        if len(owners) > 1:
            orig_path = edge.location.path if edge.location else ""
            orig_line = edge.location.line if edge.location else 0
            unresolved.append({
                "category": "ambiguous_package_owner",
                "blocking": True,
                "path": f"{cons_repo}/{orig_path}" if orig_path else cons_repo,
                "line": orig_line,
                "expression": ext_qn,
                "reason": "package declared by multiple workspace repositories",
                "candidates": owners,
            })
            continue
        if len(owners) != 1:
            continue
        prov_repo = owners[0]
        target_ws_id = None
        for mod_key, (m_repo, m_ws_id) in sorted(repo_modules_by_name.items()):
            if m_repo == prov_repo and (mod_key == ext_qn or mod_key.endswith(f":{root_pkg}") or mod_key.startswith(root_pkg)):
                target_ws_id = m_ws_id
                break
        if target_ws_id is None:
            # Link to producer repository node cleanly if no exact root module matched
            target_ws_id = make_node_id(NodeKind.REPOSITORY, f"{prov_repo}::repository")
        if target_ws_id in fed.nodes:
            fed.add_edge(
                Edge(
                    src=cons_src_ws,
                    dst=target_ws_id,
                    kind=EdgeKind.DEPENDS_ON,
                    method="workspace_package_manifest",
                    resolution=Resolution.RESOLVED,
                    confidence=Confidence.DECLARED,
                    location=_scoped_location(cons_repo, edge.location),
                    meta={"bridge": "package_dependency", "consumer_repo": cons_repo, "provider_repo": prov_repo, "package": ext_qn},
                )
            )
            bridges.append({
                "kind": "package_dependency",
                "consumer_repo": cons_repo,
                "provider_repo": prov_repo,
                "target": ext_qn,
                "provenance": "declared",
            })

    # 3. Explicit manifest contracts & depends_on links
    for spec in manifest.contracts:
        prov_repo_node = make_node_id(NodeKind.REPOSITORY, f"{spec.provider}::repository")
        cons_repo_node = make_node_id(NodeKind.REPOSITORY, f"{spec.consumer}::repository")
        # Link matching consumer service endpoints/nodes to provider target where possible
        sig = _normalize_endpoint_signature(spec.target)
        matched_prov = [ep_ws for rid, ep_ws in ep_providers.get(sig, []) if rid == spec.provider] if sig else []
        dst_id = matched_prov[0] if matched_prov else prov_repo_node
        if cons_repo_node in fed.nodes and dst_id in fed.nodes:
            fed.add_edge(
                Edge(
                    src=cons_repo_node,
                    dst=dst_id,
                    kind=EdgeKind.DEPENDS_ON,
                    method="workspace_manifest_contract",
                    resolution=Resolution.DECLARED,
                    confidence=Confidence.DECLARED,
                    meta={"bridge": "declared_contract", "protocol": spec.protocol, "target": spec.target},
                )
            )
            bridges.append({
                "kind": "declared_contract",
                "consumer_repo": spec.consumer,
                "provider_repo": spec.provider,
                "target": spec.target,
                "provenance": "declared",
            })

    dedup_bridges: list[dict[str, Any]] = []
    seen_bridge_keys: set[tuple[str, str, str, str]] = set()
    for b in bridges:
        key = (b["kind"], b["consumer_repo"], b["provider_repo"], b["target"])
        if key not in seen_bridge_keys:
            seen_bridge_keys.add(key)
            dedup_bridges.append(b)
    dedup_bridges.sort(key=lambda b: (b["kind"], b["consumer_repo"], b["provider_repo"], b["target"]))
    return dedup_bridges, resolved_http_sites


def workspace_status(root: str, *, manifest_path: str | None = None) -> dict[str, Any]:
    manifest = load_workspace_manifest(root, manifest_path=manifest_path)
    repo_rows: list[dict[str, Any]] = []
    missing_required = 0
    for spec in manifest.repositories:
        exists = os.path.isdir(spec.abs_path)
        is_git = gitutil.is_repository(spec.abs_path) if exists else False
        head = gitutil.rev_parse(spec.abs_path, "HEAD") if is_git else None
        if spec.required and not exists:
            missing_required += 1
        repo_rows.append({
            **spec.to_dict(),
            "exists": exists,
            "is_git": is_git,
            "head_sha": head or "",
            "state": "ready" if exists else ("missing_required" if spec.required else "missing_optional"),
        })
    status = "PARTIAL" if missing_required else "READY"
    return {
        "schema_version": WORKSPACE_SCHEMA_VERSION,
        "name": manifest.name,
        "status": status,
        "missing_required_count": missing_required,
        "repositories": repo_rows,
        "contracts": [c.to_dict() for c in manifest.contracts],
    }


def _lift_change(
    ch: EntityChange,
    spec: WorkspaceRepoSpec,
    id_map_old: dict[str, str],
    id_map_new: dict[str, str],
) -> EntityChange:
    target_map = id_map_old if ch.side == "old" else id_map_new
    ws_node_id = target_map.get(ch.node_id)
    if ws_node_id is None:
        ws_node_id = make_node_id(NodeKind(ch.node_kind), f"{spec.repo_id}::{ch.qualname}")
    ws_qn = f"{spec.repo_id}::{ch.qualname}"
    return EntityChange(
        node_id=ws_node_id,
        category=ch.category,
        side=ch.side,
        node_kind=ch.node_kind,
        qualname=ws_qn,
        path=f"{spec.repo_id}/{ch.path}" if ch.path else spec.repo_id,
        line=ch.line,
        detail=f"[{spec.repo_id}] {ch.detail}" if ch.detail else f"[{spec.repo_id}]",
        rule_hint=ch.rule_hint,
        possibly_renamed_from=ch.possibly_renamed_from,
        other_categories=list(ch.other_categories),
        behavioral_signals=list(ch.behavioral_signals),
        boundary_suggestions=list(ch.boundary_suggestions),
    )


def analyze_workspace(
    root: str,
    *,
    manifest_path: str | None = None,
    mode: str = "working-tree",
    base: str | None = None,
    head: str | None = None,
    direct: bool = False,
    use_cache: bool = True,
    max_depth: int = 12,
    max_nodes: int = 5000,
    max_findings: int = 1000,
) -> dict[str, Any]:
    """Analyze a multi-repository workspace cleanly and propagate cross-repo consequences."""
    manifest = load_workspace_manifest(root, manifest_path=manifest_path)

    old_fed = Graph("ws:old", label="workspace:old")
    new_fed = Graph("ws:new", label="workspace:new")
    fed_changes = ChangeSet(old_snapshot="ws:old", new_snapshot="ws:new", changes=[], file_changes=[])

    old_ep_prov: dict[str, list[tuple[str, str]]] = {}
    old_ep_cons: list[tuple[str, str, Node, Edge]] = []
    old_unmatched_http: list[tuple[str, str, dict[str, Any]]] = []
    old_ext_cons: list[tuple[str, str, str, Edge]] = []
    old_mods: dict[str, tuple[str, str]] = {}
    old_events: dict[str, str] = {}

    new_ep_prov: dict[str, list[tuple[str, str]]] = {}
    new_ep_cons: list[tuple[str, str, Node, Edge]] = []
    new_unmatched_http: list[tuple[str, str, dict[str, Any]]] = []
    new_ext_cons: list[tuple[str, str, str, Edge]] = []
    new_mods: dict[str, tuple[str, str]] = {}
    new_events: dict[str, str] = {}

    pkg_map: dict[str, set[str]] = {}
    ws_unresolved: list[dict[str, Any]] = []
    limitations: list[dict[str, Any]] = []
    repo_summaries: list[dict[str, Any]] = []
    missing_required = 0

    for spec in manifest.repositories:
        if not os.path.isdir(spec.abs_path):
            if spec.required:
                missing_required += 1
                limitations.append({
                    "code": "WORKSPACE_MISSING_REQUIRED_REPO",
                    "severity": "blocking",
                    "repo": spec.repo_id,
                    "message": f"required workspace repository missing: {spec.rel_path}",
                })
            else:
                limitations.append({
                    "code": "WORKSPACE_MISSING_OPTIONAL_REPO",
                    "severity": "warning",
                    "repo": spec.repo_id,
                    "message": f"optional workspace repository missing: {spec.rel_path}",
                })
            repo_summaries.append({
                "id": spec.repo_id,
                "status": "PARTIAL" if spec.required else "MISSING_OPTIONAL",
                "present": False,
                "changes": 0,
            })
            continue

        cfg = load_config(spec.abs_path)
        workflows = load_workflows(spec.abs_path)
        services = load_services_file(spec.abs_path)
        cache = FactCache(spec.abs_path, config_fingerprint=cfg.fingerprint()) if use_cache else None
        try:
            old_snap, new_snap, comparison = select_snapshots(
                spec.abs_path, cfg, mode=mode, base=base, head=head, direct=direct
            )
            old_b = _build(old_snap, workflows, cache, services)
            new_b = _build(new_snap, workflows, cache, services)
        finally:
            if cache is not None:
                cache.close()

        pkg_map[spec.repo_id] = _repo_package_names(new_snap)
        id_map_old = _merge_repo_into_workspace(
            old_fed,
            old_b.graph,
            spec,
            pkg_map[spec.repo_id],
            ep_providers=old_ep_prov,
            ep_consumers=old_ep_cons,
            event_nodes=old_events,
            ext_consumers=old_ext_cons,
            repo_modules_by_name=old_mods,
        )
        id_map_new = _merge_repo_into_workspace(
            new_fed,
            new_b.graph,
            spec,
            pkg_map[spec.repo_id],
            ep_providers=new_ep_prov,
            ep_consumers=new_ep_cons,
            event_nodes=new_events,
            ext_consumers=new_ext_cons,
            repo_modules_by_name=new_mods,
        )
        for item in getattr(old_b, "unmatched_http_consumers", []):
            ws_src = id_map_old.get(item.get("src_node_id", ""))
            if ws_src:
                old_unmatched_http.append((spec.repo_id, ws_src, item))
        for item in getattr(new_b, "unmatched_http_consumers", []):
            ws_src = id_map_new.get(item.get("src_node_id", ""))
            if ws_src:
                new_unmatched_http.append((spec.repo_id, ws_src, item))

        cs = compute_changes(old_b.graph, new_b.graph, old_snapshot=old_snap, new_snapshot=new_snap)
        c_entities, c_notes = contract_changes(
            old_snap, new_snap, old_b.graph, new_b.graph, services=services
        )
        cs.changes.extend(c_entities)
        cs.notes.extend(c_notes)

        for fc in cs.file_changes:
            fed_changes.file_changes.append(
                FileChange(
                    path=f"{spec.repo_id}/{fc.path}",
                    status=fc.status,
                    semantic=fc.semantic,
                    reason=fc.reason,
                )
            )
        for ch in cs.changes:
            fed_changes.changes.append(_lift_change(ch, spec, id_map_old, id_map_new))
        for u in new_b.unresolved:
            rec = dict(u)
            rec["repo_id"] = spec.repo_id
            rec["path"] = f"{spec.repo_id}/{u.get('path', '')}"
            ws_unresolved.append(rec)
            if u.get("blocking", True):
                limitations.append({
                    "code": "REPO_UNRESOLVED",
                    "severity": "blocking",
                    "repo": spec.repo_id,
                    "message": sanitize(str(u.get("reason") or "unresolved reference"), 160),
                })

        for perr in getattr(new_b, "parse_errors", []) or []:
            limitations.append({
                "code": "PARSE_ERRORS",
                "severity": "blocking",
                "repo": spec.repo_id,
                "message": sanitize(f"parse error in {spec.repo_id}/{perr.get('path', '')}", 160),
            })

        unsupported_cnt = sum(
            1 for ent in new_snap.entries
            if ent.classification == "unsupported"
            and os.path.splitext(ent.rel_path)[1].lstrip(".").lower() in {
                "c", "cc", "cpp", "cs", "go", "java", "kt", "kts", "php", "rb", "rs", "scala", "swift"
            }
        )
        if unsupported_cnt:
            limitations.append({
                "code": "UNSUPPORTED_LANGUAGES",
                "severity": "blocking",
                "repo": spec.repo_id,
                "count": unsupported_cnt,
                "message": f"{unsupported_cnt} unsupported code file(s) in {spec.repo_id}",
            })

        repo_summaries.append({
            "id": spec.repo_id,
            "present": True,
            "head_sha": getattr(comparison, "head_commit", "") or "",
            "old_snapshot_id": old_snap.snapshot_id,
            "new_snapshot_id": new_snap.snapshot_id,
            "nodes": len(new_b.graph.nodes),
            "edges": len(new_b.graph.edges),
            "changes": len(cs.changes),
            "blocking_unresolved": sum(1 for u in new_b.unresolved if u.get("blocking", True)),
        })

    _wire_cross_repo_bridges(
        old_fed,
        manifest,
        pkg_map,
        old_ep_prov,
        old_ep_cons,
        old_unmatched_http,
        old_ext_cons,
        old_mods,
        [],
    )
    prior_unres_count = len(ws_unresolved)
    bridges_new, resolved_http_sites = _wire_cross_repo_bridges(
        new_fed,
        manifest,
        pkg_map,
        new_ep_prov,
        new_ep_cons,
        new_unmatched_http,
        new_ext_cons,
        new_mods,
        ws_unresolved,
    )
    for new_u in ws_unresolved[prior_unres_count:]:
        if new_u.get("blocking", True):
            limitations.append({
                "code": str(new_u.get("category") or "WORKSPACE_AMBIGUITY").upper(),
                "severity": "blocking",
                "repo": str(new_u.get("path", "")).split("/", 1)[0],
                "message": sanitize(str(new_u.get("reason") or "cross-repo ambiguity"), 160),
            })
    if resolved_http_sites:
        ws_unresolved = [
            u for u in ws_unresolved
            if not (
                u.get("category") == "unmatched_api_consumer"
                and (u.get("repo_id"), u.get("path", "").split("/", 1)[-1], int(u.get("line") or 0))
                in resolved_http_sites
            )
        ]
        still_unmatched_repos = {
            u.get("repo_id") for u in ws_unresolved if u.get("category") == "unmatched_api_consumer"
        }
        bridged_clean_repos = {x[0] for x in resolved_http_sites} - still_unmatched_repos
        if bridged_clean_repos:
            limitations = [
                lim for lim in limitations
                if not (
                    lim.get("code") == "REPO_UNRESOLVED"
                    and "no declared operation matches" in lim.get("message", "")
                    and lim.get("repo") in bridged_clean_repos
                )
            ]
    old_fed.finalize()
    new_fed.finalize()

    report: ImpactReport = analyze_impact(
        old_fed,
        new_fed,
        fed_changes,
        max_depth=max_depth,
        max_nodes=max_nodes,
        max_findings=max_findings,
    )
    if report.truncated or fed_changes.truncated:
        limitations.append({
            "code": "ANALYSIS_TRUNCATED",
            "severity": "blocking",
            "message": "workspace change set or impact traversal reached configured bounds",
        })
    selection = select_tests(report, fed_changes)
    selection = apply_uncertainty(selection, ws_unresolved)

    has_blocking = any(item.get("severity") == "blocking" for item in limitations) or missing_required > 0
    ws_status = "PARTIAL" if has_blocking else "COMPLETE"

    finding_dicts: list[dict[str, Any]] = []
    cross_repo_findings = 0
    for f in report.findings:
        d = f.to_dict({"old": "ws:old", "new": "ws:new"})
        c_repo = (f.change.qualname.split("::", 1)[0] if "::" in f.change.qualname else "")
        a_repo = str(f.affected.meta.get("repo_id") or "")
        is_cross = bool(c_repo and a_repo and c_repo != a_repo)
        if is_cross:
            cross_repo_findings += 1
        d["workspace"] = {
            "source_repo": c_repo,
            "affected_repo": a_repo,
            "cross_repo": is_cross,
        }
        finding_dicts.append(d)

    ws_fingerprint = stable_digest(
        [
            manifest.name,
            json.dumps(repo_summaries, sort_keys=True),
            str(len(bridges_new)),
        ]
    )[:16]

    return {
        "tool": {"name": "butterfly", "version": __version__, "schema_version": 1},
        "workspace": {
            "name": manifest.name,
            "snapshot_fingerprint": f"ws-{ws_fingerprint}",
            "repositories": repo_summaries,
            "bridges": bridges_new,
        },
        "status": ws_status,
        "limitations": limitations,
        "change_set": fed_changes.to_dict(),
        "impact": {
            "findings": finding_dicts,
            "summary": {
                **report.summary,
                "cross_repo_findings": cross_repo_findings,
                "cross_repo_bridges": len(bridges_new),
            },
        },
        "tests": selection.to_dict(),
        "graph_stats": new_fed.stats(),
        "has_cycle": has_cycle(new_fed),
        "_graph_new": new_fed,
    }
