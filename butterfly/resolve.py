"""Whole-repository resolution: facts in, typed graph out.

Resolution is deliberately conservative. When a name cannot be resolved with the
documented rules, an explicit unresolved record is produced with the reason and
(where available) candidate targets. No candidate is ever promoted to a
confirmed edge.

Documented resolution rules (see docs/LANGUAGE_SUPPORT.md):
  1. Function-local bindings shadow module names for the whole body
     (flow-insensitive, conservative).
  2. Same-module top-level definitions resolve directly.
  3. ``from module import name`` binds ``name``; ``import module as alias`` binds
     the module. Relative imports resolve against the package of the module.
  4. ``self.name`` / ``cls.name`` resolve through the class and its resolved
     bases (single unambiguous match only).
  5. A name bound to an external module resolves to an external node; calls on
     external objects do not create dependency edges.
  6. Anything else is unresolved, even if exactly one candidate exists.
"""

from __future__ import annotations

import builtins
import json
from dataclasses import dataclass, field
from typing import Any, Iterable

from . import pyextract
from .contracts import (
    ApiOperation,
    SqlStatement,
    is_secret_key,
    parse_config_keys,
    parse_migration,
    parse_openapi,
    parse_sql,
)
from .services import (
    discover_services,
    match_target_service_from_url,
    scoped_endpoint_qualname,
    service_for_path,
)
from .model import (
    Confidence,
    Edge,
    EdgeKind,
    Graph,
    Location,
    Node,
    NodeKind,
    Resolution,
    endpoint_qualname,
)
from .pyextract import CallFact, FileFacts, SymbolFact
from .source import Snapshot
from .util import sanitize, short_hash, to_posix

BUILTIN_NAMES = frozenset(dir(builtins))
JS_BUILTIN_NAMES = frozenset({
    "console", "Math", "JSON", "Promise", "Array", "Object", "Map", "Set", "WeakMap", "WeakSet",
    "Error", "TypeError", "RangeError", "SyntaxError", "Date", "Number", "String", "Boolean",
    "Symbol", "BigInt", "RegExp", "URL", "URLSearchParams", "Buffer", "process", "fetch",
    "Headers", "Request", "Response", "AbortController", "parseInt", "parseFloat", "isNaN",
    "isFinite", "encodeURIComponent", "decodeURIComponent", "encodeURI", "decodeURI",
    "setTimeout", "clearTimeout", "setInterval", "clearInterval", "queueMicrotask",
})
CONFIG_ROOTS = frozenset({"settings", "config", "cfg", "CONFIG", "app_settings", "Settings"})

#: Kinds whose names live in a global namespace and merge across files.
_GLOBAL_NAMESPACES = frozenset(
    {
        NodeKind.ENDPOINT,
        NodeKind.EVENT,
        NodeKind.TABLE,
        NodeKind.COLUMN,
        NodeKind.CONFIG_KEY,
        NodeKind.ENV_VAR,
        NodeKind.EXTERNAL,
        NodeKind.WORKFLOW,
    }
)
#: Unresolved categories that are informational: the receiver is a value whose
#: type is untracked, so this is not evidence of a missing repository dependency.
_INFORMATIONAL_CATEGORIES = frozenset({"local_binding", "instance_attribute"})

MAX_UNRESOLVED = 5000
EXTERNAL_IMPORT_METHOD = "import_statement"

_NODE_KIND_BY_SYMBOL = {
    "function": NodeKind.FUNCTION,
    "method": NodeKind.METHOD,
    "class": NodeKind.CLASS,
    "interface": NodeKind.CLASS,
    "constant": NodeKind.CONSTANT,
    "type_alias": NodeKind.CONSTANT,
    "namespace": NodeKind.MODULE,
    "test": NodeKind.TEST,
}


@dataclass
class Binding:
    kind: str  # module | symbol | external | unresolved
    target: str = ""
    reason: str = ""


@dataclass
class ClassInfo:
    qualname: str
    node_id: str
    module: str
    path: str
    methods: dict[str, str] = field(default_factory=dict)
    bases_text: list[str] = field(default_factory=list)
    bases: list[str] = field(default_factory=list)
    attr_assignments: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    attr_annotations: dict[str, str] = field(default_factory=dict)


@dataclass
class ModuleInfo:
    name: str
    path: str
    facts: FileFacts
    is_package: bool
    node_id: str = ""
    top_symbols: dict[str, str] = field(default_factory=dict)
    bindings: dict[str, Binding] = field(default_factory=dict)
    all_exports: list[str] | None = None
    router_prefixes: dict[str, str] = field(default_factory=dict)
    event_namespaces: dict[str, str] = field(default_factory=dict)


@dataclass
class Candidate:
    node_id: str | None
    kind: str  # ok | builtin | external | unresolved
    reason: str = ""
    candidates: list[str] = field(default_factory=list)
    resolution: Resolution = Resolution.RESOLVED
    confidence: Confidence = Confidence.STATIC
    method: str = ""
    note: str = ""


@dataclass
class BuildResult:
    graph: Graph
    facts: list[FileFacts]
    coverage: dict[str, Any]
    unresolved: list[dict[str, Any]]
    diagnostics: list[dict[str, Any]]
    parse_errors: list[dict[str, Any]]
    unmatched_http_consumers: list[dict[str, Any]] = field(default_factory=list)


def build_graph(
    snapshot: Snapshot,
    *,
    workflows: list[Any] | None = None,
    services: list[Any] | None = None,
    max_unresolved: int = MAX_UNRESOLVED,
    fact_provider: Any = None,
) -> BuildResult:
    """Build a snapshot graph.

    ``fact_provider`` is an optional ``(entry, module, text) -> FileFacts`` callable
    used by the cache. It may only affect *speed*: the provider must return the
    same facts a fresh extraction would, so graph output stays canonical.
    """
    builder = _Builder(
        snapshot,
        workflows or [],
        max_unresolved,
        fact_provider,
        services=services,
    )
    return builder.build()


class _Builder:
    def __init__(self, snapshot: Snapshot, workflows: list[Any], max_unresolved: int,
                 fact_provider: Any = None, *, services: list[Any] | None = None) -> None:
        self.snapshot = snapshot
        self.fact_provider = fact_provider
        self.graph = Graph(snapshot.snapshot_id, snapshot.label)
        self.workflows = workflows
        self.services = list(services) if services is not None else discover_services(snapshot)
        self.max_unresolved = max_unresolved
        self.modules: dict[str, ModuleInfo] = {}
        self.classes: dict[str, ClassInfo] = {}
        self._by_qualname: dict[str, str] = {}
        self._by_path_line_name: dict[tuple[str, int, str], str] = {}
        self._by_path_class_member: dict[tuple[str, str, str], str] = {}
        self._by_short_name: dict[str, list[str]] = {}
        self._facts_by_qualname: dict[str, SymbolFact] = {}
        self._scope_bindings: dict[str, dict[str, Any]] = {}
        self._scope_modules: dict[str, str] = {}
        self._active_aliases: set[tuple[str, str]] = set()
        self.unresolved: list[dict[str, Any]] = []
        self.diagnostics: list[dict[str, Any]] = []
        self.parse_errors: list[dict[str, Any]] = []
        self.coverage: dict[str, Any] = {}
        self.unmatched_http_consumers: list[dict[str, Any]] = []
        self._unresolved_overflow = 0

    # ------------------------------------------------------------------
    # Node and edge helpers
    # ------------------------------------------------------------------
    def _add_node(self, kind: NodeKind, qualname: str, path: str = "", line: int = 0,
                  end_line: int | None = None, meta: dict[str, Any] | None = None) -> str:
        from .model import make_node_id

        node_id = make_node_id(kind, qualname)
        existing = self.graph.nodes.get(node_id)
        if existing is not None and kind in _GLOBAL_NAMESPACES:
            # Endpoints, tables, columns, config keys, events, workflows and
            # external dependencies live in global namespaces: the same name is
            # the same entity even when declared in several files.
            if meta:
                for key, value in meta.items():
                    existing.meta.setdefault(key, value)
            return node_id
        if existing is not None:
            if existing.location is not None and path and existing.location.path != path:
                node_id = make_node_id(kind, qualname, path_hint=path)
                if node_id in self.graph.nodes:
                    return node_id
            else:
                if meta:
                    for key, value in meta.items():
                        existing.meta.setdefault(key, value)
                return node_id
        name = qualname if kind in (NodeKind.ENDPOINT, NodeKind.EVENT) else qualname.split(".")[-1]
        self.graph.add_node(
            Node(
                id=node_id,
                kind=kind,
                name=name,
                qualname=qualname,
                location=Location(path, line, end_line) if path else None,
                meta=dict(meta or {}),
            )
        )
        if path and line > 0 and kind in (
            NodeKind.FUNCTION,
            NodeKind.METHOD,
            NodeKind.CLASS,
            NodeKind.CONSTANT,
            NodeKind.TEST,
        ):
            norm_path = path.replace("\\", "/")
            self._by_path_line_name.setdefault((norm_path, line, name), node_id)
            if kind is NodeKind.METHOD and qualname.count(".") >= 2:
                cls_short = qualname.rsplit(".", 2)[-2]
                self._by_path_class_member.setdefault((norm_path, cls_short, name), node_id)
        return node_id

    def _add_edge(self, src: str | None, dst: str | None, kind: EdgeKind, *, path: str = "",
                  line: int = 0, method: str = "", resolution: Resolution = Resolution.RESOLVED,
                  confidence: Confidence = Confidence.STATIC, note: str = "",
                  meta: dict[str, Any] | None = None) -> bool:
        if not src or not dst:
            return False
        edge = Edge(
            src=src,
            dst=dst,
            kind=kind,
            method=method or "unknown",
            resolution=resolution,
            confidence=confidence,
            location=Location(path, line) if path else None,
            note=note,
            meta=dict(meta or {}),
        )
        return self.graph.add_edge(edge)

    def _record_unresolved(self, *, path: str, line: int, expression: str, category: str,
                           reason: str, enclosing: str, candidates: Iterable[str] = (),
                           effect: str = "dependency not established; may hide a real consumer",
                           snapshot: str = "head", blocking: bool = True) -> None:
        if len(self.unresolved) >= self.max_unresolved:
            self._unresolved_overflow += 1
            return
        self.unresolved.append(
            {
                "snapshot": snapshot,
                "path": path,
                "line": line,
                "expression": sanitize(expression, 160),
                "category": category,
                "reason": reason,
                "enclosing": enclosing,
                "candidates": sorted(set(candidates))[:8],
                "effect": effect,
                "blocking": blocking,
            }
        )

    # ------------------------------------------------------------------
    # Build pipeline
    # ------------------------------------------------------------------
    def build(self) -> BuildResult:
        self._create_repository_node()
        facts = self._extract_python() + self._extract_ts_js()
        self._create_modules(facts)
        self._create_symbols()
        self._resolve_imports()
        self._resolve_bases()
        self._create_endpoints()
        self._apply_openapi()
        self._resolve_type_refs(facts)
        self._resolve_calls(facts)
        self._resolve_reads(facts)
        self._apply_env_reads(facts)
        self._apply_sql(facts)
        self._apply_config_files()
        self._apply_config_declarations(facts)
        self._apply_workflows()
        self.graph.finalize()
        self._finish_coverage(facts)
        return BuildResult(
            graph=self.graph,
            facts=facts,
            coverage=self.coverage,
            unresolved=self.unresolved,
            diagnostics=self.diagnostics + list(self.graph.diagnostics),
            parse_errors=self.parse_errors,
            unmatched_http_consumers=self.unmatched_http_consumers,
        )

    def _create_repository_node(self) -> None:
        label = self.snapshot.label
        self._add_node(NodeKind.REPOSITORY, label or "repository", meta={"snapshot": label})

    # -- extraction -----------------------------------------------------
    def _extract_python(self) -> list[FileFacts]:
        python_entries = [e for e in self.snapshot.analysed() if e.language == "python"]
        names = self._assign_module_names(python_entries)
        facts: list[FileFacts] = []
        for entry in python_entries:
            module = names[entry.rel_path]
            text = self.snapshot.text(entry.rel_path)
            if self.fact_provider is not None:
                fact = self.fact_provider(entry, module, text)
            else:
                fact = pyextract.extract_python(
                    entry.rel_path,
                    module,
                    text,
                    entry.content_hash or "",
                    is_package=entry.rel_path.endswith("/__init__.py")
                    or entry.rel_path == "__init__.py",
                )
            facts.append(fact)
            if fact.status != "ok":
                self.parse_errors.append(
                    {
                        "path": fact.path,
                        "error": fact.error,
                        "impact": "file contributes no symbols; its dependencies are unknown",
                    }
                )
        return facts

    def _extract_ts_js(self) -> list[FileFacts]:
        ts_entries = [
            e for e in self.snapshot.analysed()
            if e.language in ("typescript", "javascript")
        ]
        if not ts_entries:
            return []
        from .adapters import ir_to_file_facts
        from .tsadapter import _parse_tsconfig_from_snapshot, extract_ts_js_batch, ts_module_name_for

        context_files: dict[str, str] = {}
        seen: dict[str, str] = {}
        targets: list[tuple[str, str, str, str, str, bool]] = []
        for entry in sorted(ts_entries, key=lambda e: e.rel_path):
            text = self.snapshot.text(entry.rel_path)
            context_files[entry.rel_path] = text
            mod_name, is_pkg = ts_module_name_for(entry.rel_path)
            mod_name = mod_name or entry.rel_path
            holder = seen.get(mod_name)
            if holder is not None:
                renamed = f"{mod_name}#{short_hash(entry.rel_path, 8)}"
                self.diagnostics.append(
                    {
                        "code": "W_MODULE_NAME_COLLISION",
                        "message": "two modules map to the same name; disambiguated second",
                        "module": mod_name,
                        "kept": holder,
                        "renamed": entry.rel_path,
                        "new_module": renamed,
                    }
                )
                mod_name = renamed
            seen.setdefault(mod_name, entry.rel_path)
            targets.append((
                entry.rel_path,
                mod_name,
                entry.language or "typescript",
                text,
                entry.content_hash or "",
                is_pkg,
            ))

        tsconfig = _parse_tsconfig_from_snapshot(self.snapshot)
        ts_env_digest = short_hash(
            json.dumps({"tsconfig": tsconfig, "files": sorted(context_files)}, sort_keys=True),
            16,
        )
        cache = getattr(self.fact_provider, "cache", None) if self.fact_provider is not None else None
        ordered_facts: list[FileFacts | None] = [None] * len(targets)
        misses: list[tuple[int, str, str, tuple[str, str, str, str, str, bool]]] = []
        for idx, target in enumerate(targets):
            rel_path, _mod_name, _lang, _text, orig_hash, _is_pkg = target
            eff_hash = f"{orig_hash}:{ts_env_digest}" if orig_hash else ""
            if cache is not None and eff_hash:
                cached = cache.get(rel_path, eff_hash)
                if cached is not None:
                    cached.content_hash = orig_hash
                    ordered_facts[idx] = cached
                    continue
            misses.append((idx, orig_hash, eff_hash, target))

        if misses:
            ir_modules = extract_ts_js_batch(
                [item[3] for item in misses],
                context_files=context_files,
                tsconfig=tsconfig,
            )
            for (idx, orig_hash, eff_hash, _target), ir in zip(misses, ir_modules):
                fact = ir_to_file_facts(ir)
                if cache is not None and fact.status == "ok" and eff_hash:
                    fact.content_hash = eff_hash
                    cache.put(fact)
                    fact.content_hash = orig_hash
                ordered_facts[idx] = fact

        facts: list[FileFacts] = [fact for fact in ordered_facts if fact is not None]
        backend_warned = False
        for fact in facts:
            if fact.status == "unsupported_backend" and not backend_warned:
                backend_warned = True
                self.diagnostics.append(
                    {
                        "code": "TS_BACKEND_UNAVAILABLE",
                        "message": fact.error or "TypeScript backend unavailable",
                        "path": fact.path,
                    }
                )
            if fact.status != "ok":
                self.parse_errors.append(
                    {
                        "path": fact.path,
                        "error": fact.error,
                        "impact": "TS/JS file could not be fully analyzed; dependencies are unknown",
                    }
                )
            for u in fact.unresolved:
                self._record_unresolved(
                    path=u.get("path", fact.path),
                    line=int(u.get("line", 0)),
                    expression=u.get("expression", ""),
                    category=u.get("category", "unknown"),
                    reason=u.get("reason", "dynamic TS/JS construct"),
                    enclosing=u.get("enclosing", fact.module),
                    candidates=u.get("candidates") or (),
                    blocking=bool(u.get("blocking", True)),
                )
        return facts

    def _assign_module_names(self, entries: list[Any]) -> dict[str, str]:
        init_dirs = {
            e.rel_path.rsplit("/", 1)[0]
            for e in entries
            if e.rel_path.endswith("__init__.py") and "/" in e.rel_path
        }
        proposed: dict[str, str] = {}
        seen: dict[str, str] = {}
        for entry in sorted(entries, key=lambda e: e.rel_path):
            module, _is_package = pyextract.module_name_for(entry.rel_path, init_dirs)
            module = module or entry.rel_path
            holder = seen.get(module)
            if holder is not None:
                renamed = f"{module}#{short_hash(entry.rel_path, 8)}"
                self.diagnostics.append(
                    {
                        "code": "W_MODULE_NAME_COLLISION",
                        "message": "two files map to the same module name; the second is "
                                   "disambiguated and imports resolve to the first",
                        "module": module,
                        "kept": holder,
                        "renamed": entry.rel_path,
                        "new_module": renamed,
                    }
                )
                module = renamed
            seen.setdefault(module, entry.rel_path)
            proposed[entry.rel_path] = module
        return proposed

    # -- modules and symbols --------------------------------------------
    @staticmethod
    def _module_export_signature(fact: FileFacts) -> str | None:
        exports = getattr(fact, "exports", None) or []
        if not exports:
            return None
        canonical = sorted(
            (
                str(exp.get("name") or ""),
                str(exp.get("target") or ""),
                str(exp.get("source") or ""),
                bool(exp.get("is_default", False)),
                bool(exp.get("is_reexport", False)),
            )
            for exp in exports
            if isinstance(exp, dict)
        )
        if not canonical:
            return None
        return short_hash(json.dumps(canonical, separators=(",", ":")), 16)

    def _create_modules(self, facts: list[FileFacts]) -> None:
        for fact in facts:
            lang = getattr(fact, "language", "python") or "python"
            meta: dict[str, Any] = {
                "language": lang,
                "is_package": fact.is_package,
                "is_test_file": fact.is_test_file,
            }
            export_sig = self._module_export_signature(fact)
            if export_sig is not None:
                meta["hashes"] = {"signature": export_sig}
            node_id = self._add_node(NodeKind.MODULE, fact.module, fact.path, 1,
                                     meta=meta)
            self.modules[fact.module] = ModuleInfo(
                name=fact.module,
                path=fact.path,
                facts=fact,
                is_package=fact.is_package,
                node_id=node_id,
                all_exports=list(fact.all_exports) if fact.all_exports is not None else None,
                router_prefixes=dict(fact.router_prefixes),
                event_namespaces=dict(fact.event_namespaces),
            )
            self._by_qualname[fact.module] = node_id
            for scope_name, scope_info in fact.scope_bindings.items():
                self._scope_bindings[scope_name] = scope_info
                self._scope_modules[scope_name] = fact.module

    def _create_symbols(self) -> None:
        for module in self.modules.values():
            class_attrs = module.facts.class_attributes
            for fact in module.facts.symbols:
                kind = _NODE_KIND_BY_SYMBOL.get(fact.kind, NodeKind.FUNCTION)
                meta = {
                    "public": fact.is_public,
                    "async": fact.is_async,
                    "hashes": dict(fact.hashes),
                    "params": list(fact.params),
                    "returns": fact.returns,
                    "decorators": list(fact.decorators),
                }
                if fact.kind == "test":
                    meta["test"] = True
                node_id = self._add_node(kind, fact.qualname, module.path, fact.lineno,
                                         fact.end_lineno, meta)
                self._by_qualname[fact.qualname] = node_id
                self._by_short_name.setdefault(fact.qualname.split(".")[-1], []).append(node_id)
                self._facts_by_qualname[fact.qualname] = fact
                self._scope_modules.setdefault(fact.qualname, module.name)
                if fact.kind == "class":
                    attrs = class_attrs.get(fact.qualname, {})
                    self.classes[fact.qualname] = ClassInfo(
                        qualname=fact.qualname,
                        node_id=node_id,
                        module=module.name,
                        path=module.path,
                        bases_text=list(fact.bases),
                        attr_assignments=dict(attrs.get("assignments") or {}),
                        attr_annotations=dict(attrs.get("annotations") or {}),
                    )
                if fact.kind == "method" and fact.enclosing_class:
                    info = self.classes.get(fact.enclosing_class)
                    if info is None:
                        attrs = class_attrs.get(fact.enclosing_class, {})
                        info = ClassInfo(
                            qualname=fact.enclosing_class,
                            node_id=self._by_qualname.get(fact.enclosing_class, module.node_id),
                            module=module.name,
                            path=module.path,
                            attr_assignments=dict(attrs.get("assignments") or {}),
                            attr_annotations=dict(attrs.get("annotations") or {}),
                        )
                        self.classes[fact.enclosing_class] = info
                    info.methods.setdefault(fact.name, node_id)
                if fact.parent is None:
                    module.top_symbols[fact.name] = node_id
                if fact.parent is None or fact.parent == fact.enclosing_class:
                    self._add_edge(module.node_id, node_id, EdgeKind.DEFINES,
                                   path=module.path, line=fact.lineno, method="ast_symbol_table")
                else:
                    self._add_edge(self._by_qualname.get(fact.parent), node_id, EdgeKind.DEFINES,
                                   path=module.path, line=fact.lineno, method="ast_symbol_table")

    # -- imports --------------------------------------------------------
    def _resolve_imports(self) -> None:
        pending_reexports: list[tuple[ModuleInfo, Any, str, str, str]] = []
        for module in self.modules.values():
            for import_fact in module.facts.imports:
                if import_fact.module is None and import_fact.level == 0:
                    for name, alias in import_fact.names:
                        binding_name = (alias or name).split(".")[0]
                        target = name
                        module_info = self.modules.get(target)
                        top_pkg = target.split(".")[0]
                        if module_info is None and top_pkg in self.modules:
                            # ``import pkg.sub`` where pkg exists, check if top_pkg exists
                            module_info = self.modules.get(top_pkg)
                        if module_info is None and top_pkg in self._project_roots():
                            self._record_unresolved(
                                path=module.path, line=import_fact.lineno,
                                expression=f"import {name}",
                                category="unresolved_import",
                                reason="project module not found for absolute import",
                                enclosing=module.name,
                            )
                            module.bindings[binding_name] = Binding("unresolved", target)
                            continue
                        if module_info is not None:
                            exact = self.modules.get(target)
                            if exact is not None:
                                self._add_edge(module.node_id, exact.node_id, EdgeKind.IMPORTS,
                                               path=module.path, line=import_fact.lineno,
                                               method=EXTERNAL_IMPORT_METHOD)
                                module.bindings[binding_name] = Binding(
                                    "module", module_info.name if alias is None else exact.name
                                )
                            else:
                                self._record_unresolved(
                                    path=module.path, line=import_fact.lineno,
                                    expression=f"import {name}",
                                    category="unresolved_import",
                                    reason="project module not found for absolute import",
                                    enclosing=module.name,
                                )
                                module.bindings[binding_name] = Binding("unresolved", target)
                        else:
                            external = self._external_node(top_pkg)
                            self._add_edge(module.node_id, external, EdgeKind.IMPORTS,
                                           path=module.path, line=import_fact.lineno,
                                           method=EXTERNAL_IMPORT_METHOD)
                            module.bindings[binding_name] = Binding("external", target)
                    continue

                target_module = self._resolve_relative(module, import_fact.level,
                                                       import_fact.module)
                if target_module is None:
                    self._record_unresolved(
                        path=module.path, line=import_fact.lineno,
                        expression=f"from {'.' * import_fact.level}{import_fact.module or ''} import ...",
                        category="unresolved_import",
                        reason="relative import does not resolve to a file in this snapshot",
                        enclosing=module.name,
                    )
                    for name, alias in import_fact.names:
                        module.bindings[alias or name] = Binding("unresolved", name)
                    continue
                target_info = self.modules.get(target_module)
                if target_info is not None:
                    self._add_edge(module.node_id, target_info.node_id, EdgeKind.IMPORTS,
                                   path=module.path, line=import_fact.lineno,
                                   method=EXTERNAL_IMPORT_METHOD)
                elif target_module.split(".")[0] in self._project_roots():
                    # Looks like first-party code but is not in the snapshot: this
                    # is missing evidence, not an external dependency.
                    self._record_unresolved(
                        path=module.path, line=import_fact.lineno,
                        expression=f"from {target_module} import ...",
                        category="unresolved_import",
                        reason="first-party module not found in this snapshot "
                               "(deleted, excluded, or not yet created)",
                        enclosing=module.name,
                    )
                    for name, alias in import_fact.names:
                        module.bindings[alias or name] = Binding("unresolved", name)
                    continue
                else:
                    external = self._external_node(target_module.split(".")[0])
                    self._add_edge(module.node_id, external, EdgeKind.IMPORTS,
                                   path=module.path, line=import_fact.lineno,
                                   method=EXTERNAL_IMPORT_METHOD)
                for name, alias in import_fact.names:
                    if name == "*":
                        if alias:
                            # TypeScript/JS `import * as ns from './mod'`
                            if target_info is not None:
                                module.bindings[alias] = Binding("module", target_info.name)
                            else:
                                module.bindings[alias] = Binding("external", target_module)
                        elif any(
                            exp.get("name") == "*" and exp.get("is_reexport")
                            for exp in module.facts.exports
                        ) and target_info is not None:
                            for sym_name in target_info.top_symbols:
                                module.bindings.setdefault(
                                    sym_name, Binding("symbol", f"{target_info.name}.{sym_name}")
                                )
                        else:
                            self._record_unresolved(
                                path=module.path, line=import_fact.lineno,
                                expression=f"from {target_module} import *",
                                category="star_import",
                                reason="wildcard import hides imported names",
                                enclosing=module.name,
                            )
                        continue
                    binding_name = alias or name
                    if name == "default" and target_info is not None:
                        default_targets = [
                            exp.get("target")
                            for exp in target_info.facts.exports
                            if exp.get("is_default") and exp.get("target")
                        ]
                        if default_targets and default_targets[0] in target_info.top_symbols:
                            module.bindings[binding_name] = Binding(
                                "symbol", f"{target_info.name}.{default_targets[0]}"
                            )
                            continue
                    if target_info is not None and name in target_info.top_symbols:
                        module.bindings[binding_name] = Binding(
                            "symbol", f"{target_info.name}.{name}")
                        continue
                    submodule = f"{target_module}.{name}"
                    if submodule in self.modules:
                        self._add_edge(module.node_id, self.modules[submodule].node_id, EdgeKind.IMPORTS,
                                       path=module.path, line=import_fact.lineno,
                                       method=EXTERNAL_IMPORT_METHOD)
                        module.bindings[binding_name] = Binding("module", submodule)
                        continue
                    if target_info is None:
                        module.bindings[binding_name] = Binding("external", f"{target_module}.{name}")
                        continue
                    pending_reexports.append((module, import_fact, target_module, name, binding_name))
        self._resolve_reexports(pending_reexports)

    def _resolve_reexports(self, pending: list[tuple[ModuleInfo, Any, str, str, str]]) -> None:
        """Follow explicit re-exports across module bindings with cycle protection."""
        unresolved: list[tuple[ModuleInfo, Any, str, str, str]] = []
        changed = True
        remaining = list(pending)
        while remaining and changed:
            changed = False
            next_round: list[tuple[ModuleInfo, Any, str, str, str]] = []
            for item in remaining:
                module, import_fact, target_module, name, binding_name = item
                resolved = self._follow_export(target_module, name)
                if resolved is not None:
                    module.bindings[binding_name] = resolved
                    changed = True
                else:
                    next_round.append(item)
            remaining = next_round
        unresolved = remaining
        for module, import_fact, target_module, name, binding_name in unresolved:
            self._record_unresolved(
                path=module.path, line=import_fact.lineno,
                expression=f"from {target_module} import {name}",
                category="unresolved_import_symbol",
                reason="module resolved but exported name is not defined in it",
                enclosing=module.name,
            )
            module.bindings[binding_name] = Binding("unresolved", f"{target_module}.{name}")

    def _follow_export(self, module_name: str, name: str) -> Binding | None:
        visited: set[tuple[str, str]] = set()
        current_mod = module_name
        current_name = name
        for _ in range(16):
            key = (current_mod, current_name)
            if key in visited:
                return None
            visited.add(key)
            info = self.modules.get(current_mod)
            if info is None:
                return None
            if current_name == "default":
                defaults = [e.get("target") for e in info.facts.exports if e.get("is_default") and e.get("target")]
                if defaults and defaults[0] in info.top_symbols:
                    return Binding("symbol", f"{info.name}.{defaults[0]}")
            if current_name in info.top_symbols:
                return Binding("symbol", f"{info.name}.{current_name}")
            submodule = f"{current_mod}.{current_name}"
            if submodule in self.modules:
                return Binding("module", submodule)
            binding = info.bindings.get(current_name)
            if binding is None:
                return None
            if binding.kind in ("symbol", "module", "external"):
                return Binding(binding.kind, binding.target, binding.reason)
            return None
        return None

    def _project_roots(self) -> set[str]:
        return {name.split(".")[0] for name in self.modules}

    def _resolve_relative(self, module: ModuleInfo, level: int, target: str | None) -> str | None:
        if level == 0:
            return target
        parts = module.name.split(".")
        if module.is_package:
            base = parts[: max(0, len(parts) - level + 1)]
        else:
            base = parts[: max(0, len(parts) - level)]
        pieces = base + ([target] if target else [])
        return ".".join(pieces) if pieces else None

    def _external_node(self, name: str) -> str:
        return self._add_node(NodeKind.EXTERNAL, name or "unknown",
                              meta={"note": "external dependency; contents not analysed"})

    # -- inheritance ----------------------------------------------------
    def _resolve_bases(self) -> None:
        for info in self.classes.values():
            for base_text in info.bases_text:
                parts = [p for p in base_text.split(".") if p]
                if not parts:
                    continue
                candidate = self._resolve(parts, info.module, set(), None)
                if candidate.kind == "ok" and candidate.node_id:
                    node = self.graph.nodes.get(candidate.node_id)
                    if node is not None and node.kind is NodeKind.CLASS and node.qualname != info.qualname:
                        info.bases.append(node.qualname)
                        self._add_edge(info.node_id, candidate.node_id, EdgeKind.INHERITS,
                                       path=info.path, line=0, method="class_base_resolution")
                        continue
                if candidate.kind == "external":
                    continue
                self._record_unresolved(
                    path=info.path, line=0,
                    expression=f"class {info.qualname.split('.')[-1]}({base_text})",
                    category="unresolved_base_class",
                    reason=candidate.reason or "base class not resolved",
                    enclosing=info.qualname,
                    effect="inherited dependencies unavailable; method resolution may be incomplete",
                )

    # -- endpoints ------------------------------------------------------
    def _create_endpoints(self) -> None:
        for module in self.modules.values():
            for decorator in module.facts.decorators:
                if decorator.parts and decorator.parts[-1] in pyextract.SUBSCRIBE_NAMES \
                        and self._is_event_root(decorator.parts[0], module, pyextract.SUBSCRIBE_ROOTS) \
                        and decorator.args:
                    topic = self._scoped_event_name(
                        decorator.args[0], module, decorator.parts[0], decorator.keywords
                    )
                    event_id = self._add_node(NodeKind.EVENT, topic,
                                              meta={"kind": "event"})
                    handler = self._by_qualname.get(decorator.enclosing)
                    self._add_edge(handler, event_id, EdgeKind.SUBSCRIBES, path=module.path,
                                   line=decorator.lineno,
                                   method="event_subscribe_decorator")
                    continue
                if not decorator.parts or decorator.parts[-1] not in pyextract.ROUTE_METHODS:
                    continue
                raw_path = next((a for a in decorator.args if a.startswith("/")), None)
                if raw_path is None:
                    continue
                prefix = module.router_prefixes.get(decorator.parts[0], "")
                path = _join_route_path(prefix, raw_path)
                method_name = decorator.parts[-1]
                if method_name in ("route", "api_route", "websocket"):
                    declared = decorator.keywords.get("methods")
                    if isinstance(declared, list) and declared:
                        methods = [str(m).lower() for m in declared]
                    else:
                        methods = ["get"]
                else:
                    methods = [method_name]
                handler = self._by_qualname.get(decorator.enclosing)
                svc = service_for_path(module.path, self.services)
                svc_name = svc.name if svc else ""
                svc_ver = svc.api_version if svc else ""
                for method in methods:
                    qualname = scoped_endpoint_qualname(
                        method, path, service=svc_name, api_version=svc_ver
                    )
                    endpoint_id = self._add_node(
                        NodeKind.ENDPOINT, qualname, module.path, decorator.lineno,
                        meta={
                            "framework": decorator.parts[0],
                            "source": "route_decorator",
                            "service": svc_name,
                            "method": method.upper(),
                            "path": path,
                        },
                    )
                    self._add_edge(handler, endpoint_id, EdgeKind.EXPOSES_API,
                                   path=module.path, line=decorator.lineno,
                                   method="route_decorator")

    def _apply_openapi(self) -> None:
        for entry in self.snapshot.analysed():
            if entry.language != "config-json":
                continue
            lowered = entry.rel_path.lower()
            if "openapi" not in lowered and "swagger" not in lowered:
                continue
            text = self.snapshot.text(entry.rel_path)
            operations = parse_openapi(text)
            if not operations:
                self.diagnostics.append(
                    {
                        "code": "W_OPENAPI_UNPARSED",
                        "message": "OpenAPI artifact could not be parsed as JSON; contract "
                                   "analysis for it is unavailable",
                        "path": entry.rel_path,
                    }
                )
                continue
            path_svc = service_for_path(entry.rel_path, self.services)
            for operation in operations.values():
                op_svc = operation.service or (path_svc.name if path_svc else "")
                op_ver = operation.api_version or (path_svc.api_version if path_svc else "")
                qualname = scoped_endpoint_qualname(
                    operation.method, operation.path, service=op_svc, api_version=op_ver
                )
                resp_fields = sorted(
                    {
                        field
                        for props in operation.response_properties.values()
                        for field in props
                    }
                )
                endpoint_id = self._add_node(
                    NodeKind.ENDPOINT, qualname, entry.rel_path, 0,
                    meta={
                        "declared_in_openapi": entry.rel_path,
                        "service": op_svc,
                        "method": operation.method.upper(),
                        "path": operation.path,
                        "response_fields": resp_fields,
                        "request_required": list(operation.request_required),
                    },
                )
                self.coverage.setdefault("openapi_operations", 0)
                self.coverage["openapi_operations"] += 1

    # -- type references & calls ----------------------------------------
    def _resolve_type_refs(self, facts: list[FileFacts]) -> None:
        for fact in facts:
            module = self.modules.get(fact.module)
            if module is None:
                continue
            for tref in getattr(fact, "type_refs", []):
                type_name = tref.get("type_name", "")
                enclosing = tref.get("enclosing", fact.module)
                lineno = int(tref.get("lineno", 0))
                if not type_name:
                    continue
                src = self._src_node(fact, enclosing)
                target_id = module.top_symbols.get(type_name)
                if target_id is None:
                    binding = module.bindings.get(type_name)
                    if binding and binding.kind == "symbol":
                        target_id = self._by_qualname.get(binding.target)
                if target_id and target_id != src:
                    self._add_edge(
                        src,
                        target_id,
                        EdgeKind.REFERENCES,
                        path=fact.path,
                        line=lineno,
                        method="type_annotation_reference",
                    )

    def _match_http_endpoint(
        self,
        src: str | None,
        fact: FileFacts,
        call: CallFact,
        url: str,
        target_method: str,
        expr_label: str,
        *,
        strict_unmatched: bool = True,
    ) -> str | None:
        """Resolve an HTTP consumer URL against service-scoped endpoints without colliding."""
        url_svc, stripped_path = match_target_service_from_url(url, self.services)
        raw_path = _path_of(url)
        caller_svc_spec = service_for_path(fact.path, self.services)
        caller_svc = caller_svc_spec.name if caller_svc_spec else ""

        candidates: list[str] = []
        for nid, node in self.graph.nodes.items():
            if node.kind is not NodeKind.ENDPOINT:
                continue
            ep_meta = node.meta or {}
            ep_method = str(ep_meta.get("method") or "")
            ep_path = str(ep_meta.get("path") or "")
            if not ep_method or not ep_path:
                # Fallback parse from node.qualname ("svc::METHOD /path" or "METHOD /path")
                rest = node.qualname.split("::", 1)[-1]
                m_part, _, p_part = rest.partition(" ")
                ep_method = m_part.upper()
                ep_path = p_part
            if target_method != "REQUEST" and ep_method != target_method and ep_method != "ANY":
                continue
            if url_svc and ep_path == stripped_path and ep_meta.get("service", "") == url_svc:
                candidates.append(nid)
            elif ep_path == raw_path:
                candidates.append(nid)

        if not candidates:
            if src:
                self.unmatched_http_consumers.append({
                    "src_node_id": src,
                    "method": target_method,
                    "url": url,
                    "raw_path": raw_path,
                    "path": fact.path,
                    "line": call.lineno,
                    "expression": expr_label,
                })
            if strict_unmatched:
                self._record_unresolved(
                    path=fact.path,
                    line=call.lineno,
                    expression=expr_label,
                    category="unmatched_api_consumer",
                    reason=f"no declared operation matches {target_method} {raw_path}",
                    enclosing=call.enclosing,
                    effect="consumer relationship not established",
                )
                return "unresolved"
            return None

        if len(candidates) > 1 and not url_svc:
            same_service = [
                nid for nid in candidates
                if (self.graph.nodes[nid].meta or {}).get("service", "") == caller_svc
            ]
            if caller_svc and len(same_service) == 1:
                candidates = same_service
            else:
                self._record_unresolved(
                    path=fact.path,
                    line=call.lineno,
                    expression=expr_label,
                    category="ambiguous_endpoint",
                    reason=f"multiple services declare {target_method} {raw_path}; specify service base URL or manifest",
                    enclosing=call.enclosing,
                    candidates=candidates,
                    effect="cannot attribute API consumer without colliding across services",
                )
                return "unresolved"

        chosen = candidates[0]
        ep_node = self.graph.nodes[chosen]
        ep_meta = ep_node.meta or {}
        if url_svc and ep_meta.get("service", "") and ep_meta.get("service", "") != url_svc:
            self._record_unresolved(
                path=fact.path,
                line=call.lineno,
                expression=expr_label,
                category="unmatched_api_consumer",
                reason=f"service '{url_svc}' has no matching endpoint for {target_method} {raw_path}",
                enclosing=call.enclosing,
                effect="cross-service mismatch prevented",
            )
            return "unresolved"
        provenance = "contract_confirmed" if ep_meta.get("declared_in_openapi") else "statically_inferred"
        self._add_edge(
            src,
            chosen,
            EdgeKind.CONSUMES_API,
            path=fact.path,
            line=call.lineno,
            resolution=Resolution.INFERRED,
            confidence=Confidence.HEURISTIC,
            method="literal_url_match",
            note=f"matched by literal URL path ({provenance}); runtime routing may differ",
            meta={"bridge_provenance": provenance, "service": ep_meta.get("service", "")},
        )
        return "resolved"

    def _resolve_ts_http_call(
        self, call: CallFact, fact: FileFacts, src: str
    ) -> str | None:
        hint = getattr(call, "http_hint", None) or {}
        if not hint:
            return None
        if hint.get("dynamic"):
            self._record_unresolved(
                path=fact.path,
                line=call.lineno,
                expression=self._format_call_expr(call.parts),
                category="dynamic_api_consumer",
                reason="HTTP client URL is non-literal (e.g. template interpolation); consumer target unknown",
                enclosing=call.enclosing,
                blocking=True,
            )
            return "unresolved"
        url = str(hint.get("url") or "")
        method = str(hint.get("method") or "GET").upper()
        if not url:
            return None
        return self._match_http_endpoint(
            src, fact, call, url, method, self._format_call_expr(call.parts), strict_unmatched=False
        )

    # -- calls ----------------------------------------------------------
    def _resolve_calls(self, facts: list[FileFacts]) -> None:
        attempted = 0
        resolved = 0
        builtin_calls = 0
        external_calls = 0
        info_unresolved = 0
        blocking_unresolved = 0
        for fact in facts:
            module = self.modules.get(fact.module)
            if module is None:
                continue
            for call in fact.calls:
                attempted += 1
                src = self._src_node(fact, call.enclosing)
                fw_status = self._handle_framework_call(call, fact, module, src, "call")
                if fw_status == "not_handled" and getattr(call, "http_hint", None):
                    fw_status = self._resolve_ts_http_call(call, fact, src)
                if fw_status == "resolved":
                    resolved += 1
                    continue
                if fw_status == "unresolved":
                    blocking_unresolved += 1
                    continue
                if call.conditional_targets:
                    result = self._resolve_rhs_entries(
                        call.conditional_targets, [], fact.module, call.enclosing
                    ) or Candidate(None, "unresolved", "local_binding")
                elif call.receiver_call:
                    result = self._resolve_chained_constructor(call, fact.module)
                else:
                    result = self._resolve(
                        call.parts,
                        fact.module,
                        set(call.local_names),
                        call.enclosing_class,
                        enclosing=call.enclosing,
                        outer_locals=set(call.outer_locals),
                    )
                if result.kind != "ok" and getattr(call, "resolved_target", None):
                    checker_cand = self._resolve_ts_checker_target(call)
                    if checker_cand is not None:
                        result = checker_cand
                if result.kind == "ok" and result.node_id:
                    kind = EdgeKind.TESTS if self._is_test_symbol(call.enclosing) else EdgeKind.CALLS
                    self._add_edge(
                        src,
                        result.node_id,
                        kind,
                        path=fact.path,
                        line=call.lineno,
                        method=result.method or "call_resolution",
                        resolution=result.resolution,
                        confidence=result.confidence,
                        note=result.note,
                    )
                    resolved += 1
                elif result.kind == "builtin":
                    builtin_calls += 1
                    continue
                elif result.kind == "external":
                    external_calls += 1
                    continue
                else:
                    category = result.reason or result.kind
                    informational = category in _INFORMATIONAL_CATEGORIES
                    if informational:
                        info_unresolved += 1
                    else:
                        blocking_unresolved += 1
                    self._record_unresolved(
                        path=fact.path, line=call.lineno,
                        expression=self._format_call_expr(call.parts),
                        category=category,
                        reason=result.reason or "callee not resolved by documented rules",
                        enclosing=call.enclosing,
                        candidates=result.candidates,
                        blocking=not informational,
                        effect=("call receiver is a local value or instance attribute; its type "
                                "is not tracked, so method ownership is unknown")
                        if informational else
                        "dependency not established; may hide a real consumer",
                    )
        self.coverage["call_sites"] = attempted
        self.coverage["call_edges"] = resolved
        self.coverage["call_builtin"] = builtin_calls
        self.coverage["call_external"] = external_calls
        self.coverage["call_unresolved_informational"] = info_unresolved
        self.coverage["call_unresolved_blocking"] = blocking_unresolved

    def _resolve_ts_checker_target(self, call: CallFact) -> Candidate | None:
        rt = getattr(call, "resolved_target", None) or {}
        t_path = str(rt.get("path") or "").replace("\\", "/").lstrip("./")
        t_line = int(rt.get("lineno") or 0)
        t_name = str(rt.get("name") or "")
        parent_name = rt.get("parent_name")
        is_ctor = bool(rt.get("is_ctor"))
        if not t_path or not t_name:
            return None

        node_id = self._by_path_line_name.get((t_path, t_line, t_name))
        if node_id is None and parent_name:
            node_id = self._by_path_class_member.get((t_path, str(parent_name), t_name))
            if node_id is None and is_ctor:
                node_id = self._by_path_class_member.get((t_path, str(parent_name), "constructor"))
        if node_id is None and is_ctor and not parent_name:
            node_id = self._by_path_class_member.get((t_path, t_name, "constructor"))
        if node_id is None and not parent_name:
            for mod in self.modules.values():
                if mod.path.replace("\\", "/").lstrip("./") == t_path:
                    node_id = mod.top_symbols.get(t_name)
                    if node_id is not None:
                        break
        if node_id and node_id in self.graph.nodes:
            return Candidate(
                node_id,
                "ok",
                resolution=Resolution.RESOLVED,
                confidence=Confidence.STATIC,
                method="ts_typechecker",
            )
        return None

    @staticmethod
    def _format_call_expr(parts: list[str]) -> str:
        if parts and parts[0] == "__super__":
            return "super()." + ".".join(parts[1:]) + "()"
        if parts and parts[0] == "__super_explicit__" and len(parts) >= 2:
            return f"super({parts[1]}, ...)." + ".".join(parts[2:]) + "()"
        return ".".join(parts) + "()"

    def _src_node(self, fact: FileFacts, qualname: str) -> str | None:
        if qualname == fact.module:
            module = self.modules.get(fact.module)
            return module.node_id if module else None
        return self._by_qualname.get(qualname)

    def _is_test_symbol(self, qualname: str) -> bool:
        fact = self._facts_by_qualname.get(qualname)
        return bool(fact and fact.kind == "test")

    def _is_event_root(self, root: str, module: ModuleInfo, defaults: frozenset[str]) -> bool:
        if root in defaults or root in module.event_namespaces:
            return True
        binding = module.bindings.get(root)
        if binding and binding.kind == "symbol" and "." in binding.target:
            src_mod_name, sym_name = binding.target.rsplit(".", 1)
            src_mod = self.modules.get(src_mod_name)
            if src_mod and sym_name in src_mod.event_namespaces:
                return True
        return False

    def _scoped_event_name(self, topic: str, module: ModuleInfo, root: str,
                           keywords: dict[str, Any] | None = None) -> str:
        kw = keywords or {}
        for key in ("namespace", "env", "service"):
            val = kw.get(key)
            if isinstance(val, str) and val.strip():
                return f"{val.strip()}::{topic}"
        ns = module.event_namespaces.get(root)
        if not ns:
            binding = module.bindings.get(root)
            if binding and binding.kind == "symbol" and "." in binding.target:
                src_mod_name, sym_name = binding.target.rsplit(".", 1)
                src_mod = self.modules.get(src_mod_name)
                if src_mod:
                    ns = src_mod.event_namespaces.get(sym_name)
        return f"{ns}::{topic}" if ns else topic

    def _handle_framework_call(self, call: CallFact, fact: FileFacts, module: ModuleInfo,
                               src: str | None, origin: str) -> str:
        parts = call.parts
        if not parts:
            return "not_handled"
        root = parts[0]
        last = parts[-1]
        strings = call.positional_strings

        # Events: publisher / subscriber helpers on well-known roots or declared EventBus names.
        if self._is_event_root(root, module, pyextract.PUBLISH_ROOTS) and last in pyextract.PUBLISH_NAMES:
            if not strings:
                self._record_unresolved(
                    path=fact.path, line=call.lineno, expression=".".join(parts) + "()",
                    category="dynamic_event",
                    reason="event topic is not a string literal",
                    enclosing=call.enclosing,
                    effect="event subscribers cannot be linked statically",
                )
                return "unresolved"
            topic = self._scoped_event_name(strings[0], module, root, call.kw_strings)
            event_id = self._add_node(NodeKind.EVENT, topic, meta={"kind": "event"})
            self._add_edge(src, event_id, EdgeKind.PUBLISHES, path=fact.path, line=call.lineno,
                           method="event_publish_call")
            return "resolved"
        if self._is_event_root(root, module, pyextract.SUBSCRIBE_ROOTS) and last in pyextract.SUBSCRIBE_NAMES:
            if not strings:
                self._record_unresolved(
                    path=fact.path, line=call.lineno, expression=".".join(parts) + "()",
                    category="dynamic_event",
                    reason="subscribed event topic is not a string literal",
                    enclosing=call.enclosing,
                    effect="event publisher relationship is unknown",
                )
                return "unresolved"
            topic = self._scoped_event_name(strings[0], module, root, call.kw_strings)
            event_id = self._add_node(NodeKind.EVENT, topic, meta={"kind": "event"})
            self._add_edge(src, event_id, EdgeKind.SUBSCRIBES, path=fact.path, line=call.lineno,
                           method="event_subscribe_call")
            return "resolved"

        # Dynamic loading constructs: never guessed, always reported.
        if last == "import_module" or root == "importlib":
            self._record_unresolved(
                path=fact.path, line=call.lineno, expression=".".join(parts) + "()",
                category="dynamic_import",
                reason="module name is computed at runtime",
                enclosing=call.enclosing,
                effect="imported code and its dependencies are unknown",
            )
            return "unresolved"
        if parts == ["getattr"] or parts[-1] == "getattr":
            self._record_unresolved(
                path=fact.path, line=call.lineno, expression="getattr(...)",
                category="dynamic_dispatch",
                reason="attribute selected at runtime by name",
                enclosing=call.enclosing,
                effect="the selected implementation cannot be confirmed statically",
            )
            return "unresolved"
        if parts and parts[0] in ("__import__", "eval", "exec"):
            self._record_unresolved(
                path=fact.path, line=call.lineno, expression=".".join(parts) + "()",
                category="dynamic_code",
                reason="code or import evaluated at runtime",
                enclosing=call.enclosing,
                effect="no static dependency can be established",
            )
            return "unresolved"

        # HTTP clients: only literal URLs/paths, and only to declared operations.
        if root in pyextract.HTTP_CLIENT_ROOTS and last in pyextract.HTTP_METHODS:
            url = next((s for s in strings if s.startswith("/") or "://" in s), None)
            if url is None:
                self._record_unresolved(
                    path=fact.path, line=call.lineno, expression=".".join(parts) + "()",
                    category="dynamic_api_consumer",
                    reason="request URL is not a string literal",
                    enclosing=call.enclosing,
                    effect="API consumer relationship cannot be established",
                )
                return "unresolved"
            if url:
                return self._match_http_endpoint(
                    src,
                    fact,
                    call,
                    url,
                    last.upper(),
                    ".".join(parts) + "()",
                    strict_unmatched=True,
                ) or "unresolved"
        return "not_handled"

    # -- reads ----------------------------------------------------------
    def _resolve_reads(self, facts: list[FileFacts]) -> None:
        attempted = 0
        resolved = 0
        for fact in facts:
            for read in fact.reads:
                attempted += 1
                if len(read.parts) >= 2 and read.parts[0] in CONFIG_ROOTS:
                    key = ".".join(read.parts[1:])
                    config_id = self._add_node(NodeKind.CONFIG_KEY, key,
                                               meta={"secret_like": is_secret_key(key),
                                                     "read_via": read.parts[0]})
                    src = self._src_node(fact, read.enclosing)
                    self._add_edge(src, config_id, EdgeKind.CONFIGURES, path=fact.path,
                                   line=read.lineno, method="config_attribute_read",
                                   resolution=Resolution.INFERRED,
                                   confidence=Confidence.HEURISTIC,
                                   note="key identity inferred from attribute name")
                    resolved += 1
                    continue
                result = self._resolve(
                    read.parts,
                    fact.module,
                    set(read.local_names),
                    read.enclosing_class,
                    enclosing=read.enclosing,
                    outer_locals=set(read.outer_locals),
                )
                if result.kind != "ok" or not result.node_id:
                    continue
                node = self.graph.nodes.get(result.node_id)
                if node is None or node.kind in (NodeKind.MODULE, NodeKind.EXTERNAL):
                    continue
                kind = EdgeKind.TESTS if self._is_test_symbol(read.enclosing) else EdgeKind.REFERENCES
                src = self._src_node(fact, read.enclosing)
                if self._add_edge(
                    src,
                    result.node_id,
                    kind,
                    path=fact.path,
                    line=read.lineno,
                    method=result.method or "name_resolution",
                    resolution=result.resolution,
                    confidence=result.confidence,
                    note=result.note,
                ):
                    resolved += 1
        self.coverage["reference_sites"] = attempted
        self.coverage["reference_edges"] = resolved

    def _apply_env_reads(self, facts: list[FileFacts]) -> None:
        count = 0
        for fact in facts:
            for env in fact.env_reads:
                env_id = self._add_node(NodeKind.ENV_VAR, env.key,
                                        meta={"secret_like": is_secret_key(env.key)})
                src = self._src_node(fact, env.enclosing)
                if self._add_edge(src, env_id, EdgeKind.CONFIGURES, path=fact.path,
                                  line=env.lineno, method="env_var_read"):
                    count += 1
        self.coverage["env_reads"] = count

    # -- SQL ------------------------------------------------------------
    def _apply_sql(self, facts: list[FileFacts]) -> None:
        schema: dict[str, set[str]] = {}
        migrations = [e for e in self.snapshot.analysed() if e.language == "sql"]
        parsed_migrations: list[tuple[Any, list[SqlStatement]]] = []
        for entry in migrations:
            statements = parse_migration(self.snapshot.text(entry.rel_path))
            parsed_migrations.append((entry, statements))
            for statement in statements:
                for table, column, _nullable in statement.create_columns:
                    schema.setdefault(table, set()).add(column)
        for entry, statements in parsed_migrations:
            migration_id = self._add_node(NodeKind.MIGRATION, entry.rel_path,
                                          meta={"statements": len(statements)})
            for statement in statements:
                for table in statement.writes + statement.reads:
                    table_id = self._add_node(NodeKind.TABLE, table, entry.rel_path, 0,
                                              meta={"declared": True})
                    edge_kind = EdgeKind.WRITES if table in statement.writes else EdgeKind.READS
                    self._add_edge(migration_id, table_id, edge_kind, path=entry.rel_path,
                                   line=0, method="migration_sql")
                for qualified in statement.columns:
                    column_id = self._add_node(NodeKind.COLUMN, qualified, entry.rel_path, 0,
                                               meta={"declared": True})
                    self._add_edge(migration_id, column_id, EdgeKind.DEFINES
                                   if statement.kind == "create_table" else EdgeKind.WRITES,
                                   path=entry.rel_path, line=0, method="migration_sql")
        from .contracts import track_migration_sequence

        self.coverage["migrations"] = track_migration_sequence(
            [(entry.rel_path, statements) for entry, statements in parsed_migrations]
        )
        for fact in facts:
            for sql in fact.sql:
                if not sql.statement.strip():
                    self._record_unresolved(
                        path=fact.path, line=sql.lineno,
                        expression="execute(<dynamic statement>)",
                        category="dynamic_sql",
                        reason="SQL statement is not a string literal",
                        enclosing=sql.enclosing,
                        effect="database dependencies of this statement are unknown",
                    )
                    continue
                statement = parse_sql(sql.statement, schema)
                if statement is None:
                    self._record_unresolved(
                        path=fact.path, line=sql.lineno,
                        expression=sql.statement.strip().splitlines()[0][:80],
                        category="unparsed_sql",
                        reason="SQL statement shape not supported by the analyser",
                        enclosing=sql.enclosing,
                        effect="database dependencies of this statement are unknown",
                    )
                    continue
                src = self._src_node(fact, sql.enclosing)
                for table in statement.reads:
                    table_id = self._add_node(NodeKind.TABLE, table)
                    self._add_edge(src, table_id, EdgeKind.READS, path=fact.path, line=sql.lineno,
                                   method="sql_literal", meta={"statement": statement.raw_head})
                for table in statement.writes:
                    table_id = self._add_node(NodeKind.TABLE, table)
                    self._add_edge(src, table_id, EdgeKind.WRITES, path=fact.path,
                                   line=sql.lineno, method="sql_literal",
                                   meta={"statement": statement.raw_head})
                for qualified in statement.columns:
                    column_id = self._add_node(NodeKind.COLUMN, qualified)
                    self._add_edge(src, column_id, EdgeKind.REFERENCES, path=fact.path,
                                   line=sql.lineno, method="sql_literal")

    # -- configuration --------------------------------------------------
    def _apply_config_files(self) -> None:
        for entry in self.snapshot.analysed():
            if not (entry.language or "").startswith("config") and entry.language != "env":
                continue
            lowered = entry.rel_path.lower()
            if "openapi" in lowered or "swagger" in lowered:
                continue  # API artifacts are contracts, not configuration
            if lowered.startswith(".github/"):
                continue  # CI/workflow automation files are repository metadata, not runtime config
            keys = parse_config_keys(self.snapshot.text(entry.rel_path), entry.language or "")
            for key in keys:
                self._add_node(NodeKind.CONFIG_KEY, key.lstrip("."),
                               entry.rel_path, 0,
                               meta={"declared_in": entry.rel_path,
                                     "secret_like": is_secret_key(key)})

    def _apply_config_declarations(self, facts: list[FileFacts]) -> None:
        """Settings-style classes declare configuration keys.

        Only classes whose name ends with ``Settings``/``Config`` (or that live
        in a config module) are treated this way, so ordinary instance
        attributes are never mistaken for configuration.
        """
        count = 0
        for fact in facts:
            for key, lineno in fact.config_declarations:
                self._add_node(NodeKind.CONFIG_KEY, key, fact.path, lineno,
                               meta={"declared_in": fact.path,
                                     "secret_like": is_secret_key(key),
                                     "declaration_method": "settings_attribute"})
                count += 1
        self.coverage["config_declarations"] = count

    # -- workflows ------------------------------------------------------
    def _apply_workflows(self) -> None:
        for declaration in self.workflows:
            node_id = self._add_node(
                NodeKind.WORKFLOW, declaration.id,
                meta={"name": declaration.name, "criticality": declaration.criticality,
                      "description": declaration.description, "declared": True},
            )
            unresolved_members = 0
            for member in declaration.members:
                matches = self.graph.find(member)
                if not matches:
                    unresolved_members += 1
                    continue
                self._add_edge(node_id, matches[0].id, EdgeKind.DEPENDS_ON,
                               method="workflow_manifest", resolution=Resolution.DECLARED,
                               confidence=Confidence.DECLARED,
                               note="declared in .butterfly/workflows.json")
            if unresolved_members:
                self.unresolved.append(
                    {
                        "snapshot": "head",
                        "path": ".butterfly/workflows.json",
                        "line": 0,
                        "expression": f"workflow {declaration.id}",
                        "category": "unresolved_workflow_member",
                        "reason": f"{unresolved_members} declared member(s) not found in the graph",
                        "enclosing": declaration.id,
                        "candidates": [],
                        "effect": "workflow coverage is incomplete",
                    }
                )

    # ------------------------------------------------------------------
    # Name resolution
    # ------------------------------------------------------------------
    def _resolve(self, parts: list[str], module_name: str, local_names: set[str],
                 enclosing_class: str | None, *, enclosing: str = "",
                 outer_locals: set[str] | None = None) -> Candidate:
        if not parts:
            return Candidate(None, "unresolved", "empty_name")
        module = self.modules.get(module_name)
        root = parts[0]
        if root == "this" and enclosing_class:
            return self._resolve_instance_chain(enclosing_class, parts[1:], module_name=module_name)
        if root == "super" and enclosing_class and len(parts) >= 2:
            return self._resolve_super_chain(enclosing_class, parts[1:])
        if root == "__super__" and enclosing_class:
            return self._resolve_super_chain(enclosing_class, parts[1:])
        if root == "__super_explicit__" and enclosing_class and len(parts) >= 2:
            return self._resolve_super_chain(enclosing_class, parts[2:], explicit_base=parts[1],
                                             module_name=module_name)
        # ``self`` and ``cls`` are parameters, but they are not ordinary locals:
        # method ownership is resolvable through the enclosing class.
        if root == "self" and enclosing_class:
            return self._resolve_instance_chain(enclosing_class, parts[1:], module_name=module_name)
        if root == "cls" and enclosing_class:
            return self._resolve_class_chain(enclosing_class, parts[1:])
        outer = outer_locals or set()
        if root in local_names or root in outer:
            return self._resolve_local_binding(
                parts, module_name, enclosing, in_current_locals=(root in local_names)
            )
        if len(parts) == 1:
            return self._resolve_bare_global(parts[0], module)
        return self._resolve_attribute_global(parts, module, enclosing_class)

    def _resolve_bare_global(self, name: str, module: ModuleInfo | None) -> Candidate:
        if module and name in module.top_symbols:
            target_id = module.top_symbols[name]
            target_node = self.graph.nodes.get(target_id)
            if target_node is not None and target_node.kind is NodeKind.CONSTANT and module.name in self._scope_bindings:
                alias_cand = self._resolve_scope_alias([name], module.name, module.name)
                if alias_cand is not None:
                    return alias_cand
            return Candidate(target_id, "ok")
        binding = module.bindings.get(name) if module else None
        if binding is not None:
            if binding.kind == "symbol":
                node_id = self._by_qualname.get(binding.target)
                if node_id:
                    return Candidate(node_id, "ok")
                return Candidate(None, "unresolved", "unresolved_import_symbol")
            if binding.kind == "module":
                target = self.modules.get(binding.target)
                return Candidate(target.node_id, "ok") if target else Candidate(
                    None, "unresolved", "unresolved_import_module")
            if binding.kind == "external":
                return Candidate(None, "external")
            return Candidate(None, "unresolved", "unresolved_import_symbol")
        if name in BUILTIN_NAMES:
            return Candidate(None, "builtin")
        if module and module.facts.language in ("typescript", "javascript") and name in JS_BUILTIN_NAMES:
            return Candidate(None, "builtin")
        return Candidate(None, "unresolved", "unknown_name",
                         candidates=self._candidates(name))

    def _resolve_attribute_global(self, parts: list[str], module: ModuleInfo | None,
                                  enclosing_class: str | None) -> Candidate:
        root = parts[0]
        if root in ("self", "cls") and enclosing_class:
            return self._resolve_instance_chain(enclosing_class, parts[1:],
                                                module_name=module.name if module else "")
        if module is not None and root in module.top_symbols:
            base_node = module.top_symbols[root]
            node = self.graph.nodes.get(base_node)
            if node is not None and node.kind is NodeKind.CLASS:
                return self._resolve_class_chain(node.qualname, parts[1:])
            if node is not None and node.kind is NodeKind.CONSTANT:
                alias_cand = self._resolve_scope_alias(parts, module.name, module.name)
                if alias_cand is not None:
                    return alias_cand
            return Candidate(None, "unresolved", "attribute_on_non_class")
        binding = module.bindings.get(root) if module else None
        if binding is not None:
            if binding.kind == "module":
                return self._resolve_module_chain(binding.target, parts[1:])
            if binding.kind == "symbol":
                node_id = self._by_qualname.get(binding.target, "")
                if node_id:
                    return self._resolve_symbol_with_tail(node_id, parts[1:])
                return Candidate(None, "unresolved", "unresolved_import_symbol")
            if binding.kind == "external":
                return Candidate(None, "external")
            return Candidate(None, "unresolved", "unresolved_import_symbol")
        if module and module.facts.language in ("typescript", "javascript") and root in JS_BUILTIN_NAMES:
            return Candidate(None, "builtin")
        return Candidate(None, "unknown_base", candidates=self._candidates(parts[-1]))

    def _resolve_module_chain(self, module_name: str, rest: list[str]) -> Candidate:
        target = self.modules.get(module_name)
        if target is None:
            return Candidate(None, "external")
        if not rest:
            return Candidate(target.node_id, "ok")
        # Walk nested submodules as far as possible: pkg.sub.mod.fn / pkg.sub.Cls.m
        current_mod = target
        idx = 0
        while idx < len(rest):
            sub_name = f"{current_mod.name}.{rest[idx]}"
            if sub_name in self.modules and idx + 1 <= len(rest):
                next_mod = self.modules[sub_name]
                if idx + 1 == len(rest):
                    return Candidate(next_mod.node_id, "ok")
                # Only step into submodule if current_mod doesn't define a top_symbol with that name
                if rest[idx] not in current_mod.top_symbols:
                    current_mod = next_mod
                    idx += 1
                    continue
            break
        remaining = rest[idx:]
        if not remaining:
            return Candidate(current_mod.node_id, "ok")
        sym_name = remaining[0]
        tail = remaining[1:]
        if sym_name in current_mod.top_symbols:
            node_id = current_mod.top_symbols[sym_name]
            return self._resolve_symbol_with_tail(node_id, tail)
        reexport = self._follow_export(current_mod.name, sym_name)
        if reexport is not None:
            if reexport.kind == "module":
                return self._resolve_module_chain(reexport.target, tail)
            if reexport.kind == "symbol":
                node_id = self._by_qualname.get(reexport.target)
                if node_id:
                    return self._resolve_symbol_with_tail(node_id, tail)
            if reexport.kind == "external":
                return Candidate(None, "external")
        qualified = f"{current_mod.name}.{'.'.join(remaining)}"
        if qualified in self._by_qualname:
            return Candidate(self._by_qualname[qualified], "ok")
        return Candidate(None, "unresolved_attribute", candidates=self._candidates(remaining[-1]))

    def _resolve_symbol_with_tail(self, node_id: str, tail: list[str]) -> Candidate:
        node = self.graph.nodes.get(node_id)
        if node is None:
            return Candidate(None, "unresolved_attribute")
        if not tail:
            return Candidate(node_id, "ok")
        if node.kind is NodeKind.CLASS:
            return self._resolve_class_chain(node.qualname, tail)
        if node.kind is NodeKind.CONSTANT:
            mod_name = ".".join(node.qualname.split(".")[:-1])
            alias_cand = self._resolve_scope_alias([node.name, *tail], mod_name, mod_name)
            if alias_cand is not None:
                return alias_cand
        return Candidate(None, "unresolved", "attribute_on_non_class")

    def _resolve_local_binding(self, parts: list[str], module_name: str,
                               enclosing: str, *, in_current_locals: bool) -> Candidate:
        root = parts[0]
        # 1. Nested function/class defined in this or an ancestor scope (unless reassigned)
        nested = self._resolve_nested_definition(enclosing, root, parts[1:], module_name)
        if nested is not None:
            return nested
        # 2. Assignment-based resolution (aliases, constructors, callable objects)
        if in_current_locals and enclosing in self._scope_bindings:
            alias_cand = self._resolve_scope_alias(parts, enclosing, module_name)
            if alias_cand is not None:
                return alias_cand
            # 3. Annotation-assisted resolution (inferred, heuristic confidence)
            ann_cand = self._resolve_from_annotation(parts, enclosing, module_name)
            if ann_cand is not None:
                return ann_cand
        return Candidate(None, "unresolved", "local_binding")

    def _resolve_nested_definition(self, enclosing: str, name: str, tail: list[str],
                                   module_name: str) -> Candidate | None:
        if not enclosing:
            return None
        scope_info = self._scope_bindings.get(enclosing, {})
        if name in scope_info.get("params", ()) or name in scope_info.get("assignments", ()):
            return None
        parts = enclosing.split(".")
        mod_len = len(module_name.split(".")) if module_name else 0
        # Only search enclosing function/class scopes (depth > mod_len); never leak
        # a local/nonlocal name to a module-level definition (depth == mod_len).
        for depth in range(len(parts), mod_len, -1):
            prefix = ".".join(parts[:depth])
            if prefix in self.classes:
                continue
            prefix_info = self._scope_bindings.get(prefix, {})
            if name in prefix_info.get("params", ()) or name in prefix_info.get("assignments", ()):
                return None
            candidate_qual = f"{prefix}.{name}"
            node_id = self._by_qualname.get(candidate_qual)
            if node_id is None:
                continue
            node = self.graph.nodes.get(node_id)
            if node is None:
                continue
            if not tail:
                return Candidate(node_id, "ok", method="nested_scope_resolution")
            if node.kind is NodeKind.CLASS:
                res = self._resolve_class_chain(node.qualname, tail)
                if res.kind == "ok":
                    res.method = "nested_scope_resolution"
                return res
            return None
        return None

    def _resolve_scope_alias(self, parts: list[str], scope_name: str,
                             module_name: str) -> Candidate | None:
        scope_info = self._scope_bindings.get(scope_name)
        if not scope_info:
            return None
        root = parts[0]
        key = (scope_name, root)
        if key in self._active_aliases:
            return None
        entries = scope_info.get("assignments", {}).get(root)
        if not entries:
            return None
        self._active_aliases.add(key)
        try:
            return self._resolve_rhs_entries(entries, parts[1:], module_name, scope_name)
        finally:
            self._active_aliases.discard(key)

    def _resolve_rhs_entries(self, entries: list[dict[str, Any]], tail: list[str],
                             module_name: str, scope_name: str) -> Candidate | None:
        # Any unknown assignment (e.g. parameter or dynamic factory) prevents static confirmation.
        if any(entry.get("kind") == "unknown" for entry in entries):
            return None
        resolved_targets: list[tuple[str, Candidate]] = []
        for entry in entries:
            rhs_parts = entry.get("parts") or []
            if not rhs_parts:
                return None
            target = self._resolve(rhs_parts, module_name, set(), None)
            resolved_targets.append((entry.get("kind", "name"), target))
        if any(t.kind == "unresolved" for _, t in resolved_targets):
            cands = sorted({cid for _, t in resolved_targets for cid in t.candidates})
            if cands:
                return Candidate(None, "unresolved", "ambiguous_receiver", candidates=cands[:8])
            return None
        if all(t.kind == "external" for _, t in resolved_targets):
            return Candidate(None, "external")
        if any(t.kind != "ok" or not t.node_id for _, t in resolved_targets):
            return None
        distinct_nodes = sorted({(kind, t.node_id) for kind, t in resolved_targets if t.node_id})
        if len(distinct_nodes) == 1:
            assign_kind, target_id = distinct_nodes[0]
            return self._apply_alias_target(assign_kind, target_id, tail)
        # Multiple distinct concrete targets (e.g. conditional expression or branch) -> ambiguous!
        candidate_ids: list[str] = []
        for assign_kind, target_id in distinct_nodes:
            applied = self._apply_alias_target(assign_kind, target_id, tail)
            if applied.kind == "ok" and applied.node_id:
                candidate_ids.append(applied.node_id)
            elif applied.candidates:
                candidate_ids.extend(applied.candidates)
            else:
                candidate_ids.append(target_id)
        return Candidate(
            None,
            "unresolved",
            "ambiguous_receiver",
            candidates=sorted(set(candidate_ids))[:8],
        )

    def _resolve_chained_constructor(self, call: CallFact, module_name: str) -> Candidate:
        base = self._resolve(
            call.receiver_call,
            module_name,
            set(call.local_names),
            call.enclosing_class,
            enclosing=call.enclosing,
            outer_locals=set(call.outer_locals),
        )
        if base.kind == "external":
            return Candidate(None, "external")
        if base.kind != "ok" or not base.node_id:
            if base.kind == "unresolved" and base.reason == "ambiguous_receiver":
                return base
            return Candidate(None, "unresolved", "local_binding")
        return self._apply_alias_target("call", base.node_id, call.parts)

    def _apply_alias_target(self, assign_kind: str, target_id: str,
                            tail: list[str]) -> Candidate:
        node = self.graph.nodes.get(target_id)
        if node is None:
            return Candidate(None, "unresolved", "local_binding")
        if node.kind is NodeKind.MODULE:
            res = self._resolve_module_chain(node.qualname, tail)
            if res.kind == "ok":
                res.method = "local_alias_resolution"
            return res
        if node.kind is NodeKind.CLASS:
            if not tail:
                if assign_kind == "call":
                    call_id, cands = self._lookup_method(node.qualname, "__call__")
                    if call_id:
                        return Candidate(call_id, "ok", method="callable_object_resolution")
                    if cands:
                        return Candidate(None, "ambiguous_method", candidates=cands)
                    return Candidate(None, "unresolved", "local_binding")
                return Candidate(target_id, "ok", method="local_alias_resolution")
            res = self._resolve_instance_chain(node.qualname, tail)
            if res.kind == "ok":
                cls_info = self.classes.get(node.qualname)
                if assign_kind == "call" and cls_info and "__new__" in cls_info.methods:
                    res.resolution = Resolution.INFERRED
                    res.confidence = Confidence.HEURISTIC
                    res.method = "custom_new_constructor"
                    res.note = "class defines __new__; runtime instance type may differ"
                else:
                    res.method = (
                        "constructor_receiver_resolution"
                        if assign_kind == "call"
                        else "local_alias_resolution"
                    )
            return res
        if assign_kind == "call" and node.kind in (NodeKind.FUNCTION, NodeKind.METHOD) and tail:
            sym_fact = self._facts_by_qualname.get(node.qualname)
            if sym_fact and sym_fact.returns:
                ret_mod = self._scope_modules.get(node.qualname, node.qualname.rsplit(".", 1)[0])
                type_cand = self._resolve_type_name(sym_fact.returns, ret_mod)
                if type_cand and type_cand.kind == "ok" and type_cand.node_id:
                    cls_node = self.graph.nodes.get(type_cand.node_id)
                    if cls_node and cls_node.kind is NodeKind.CLASS:
                        res = self._resolve_instance_chain(cls_node.qualname, tail)
                        if res.kind == "ok":
                            res.resolution = Resolution.INFERRED
                            res.confidence = Confidence.HEURISTIC
                            res.method = "factory_return_annotation"
                            res.note = "factory return type derived from annotation; runtime type may differ"
                        return res
            return Candidate(None, "unresolved", "local_binding")
        if not tail and assign_kind == "name":
            return Candidate(target_id, "ok", method="local_alias_resolution")
        return Candidate(None, "unresolved", "local_binding")

    def _resolve_from_annotation(self, parts: list[str], scope_name: str,
                                 module_name: str) -> Candidate | None:
        scope_info = self._scope_bindings.get(scope_name)
        if not scope_info:
            return None
        ann_name = scope_info.get("annotations", {}).get(parts[0])
        if not ann_name:
            return None
        type_cand = self._resolve_type_name(ann_name, module_name)
        if type_cand is None or type_cand.kind != "ok" or not type_cand.node_id:
            return None
        node = self.graph.nodes.get(type_cand.node_id)
        if node is None or node.kind is not NodeKind.CLASS:
            return None
        tail = parts[1:]
        if not tail:
            call_id, cands = self._lookup_method(node.qualname, "__call__")
            if call_id:
                return Candidate(
                    call_id,
                    "ok",
                    resolution=Resolution.INFERRED,
                    confidence=Confidence.HEURISTIC,
                    method="type_annotation",
                    note="callable type derived from annotation; runtime type may differ",
                )
            if cands:
                return Candidate(None, "ambiguous_method", candidates=cands)
            return None
        res = self._resolve_instance_chain(node.qualname, tail)
        if res.kind == "ok":
            res.resolution = Resolution.INFERRED
            res.confidence = Confidence.HEURISTIC
            res.method = "type_annotation"
            res.note = "receiver type derived from annotation; runtime type may differ"
            return res
        if res.reason == "ambiguous_method":
            return res
        return None

    def _resolve_type_name(self, ann_name: str, module_name: str) -> Candidate | None:
        parts = [p for p in ann_name.split(".") if p]
        if not parts:
            return None
        return self._resolve(parts, module_name, set(), None)

    def _resolve_super_chain(self, class_qualname: str, rest: list[str], *,
                             explicit_base: str = "", module_name: str = "") -> Candidate:
        if not rest:
            return Candidate(None, "unresolved", "unresolved_method")
        info = self.classes.get(class_qualname)
        if info is None:
            return Candidate(None, "unresolved", "unresolved_method")
        search_bases = list(info.bases)
        if explicit_base:
            target = self._resolve_type_name(explicit_base, module_name or info.module)
            if target is not None and target.kind == "ok" and target.node_id:
                t_node = self.graph.nodes.get(target.node_id)
                if t_node is not None and t_node.kind is NodeKind.CLASS:
                    if t_node.qualname == class_qualname:
                        search_bases = list(info.bases)
                    elif t_node.qualname in info.bases:
                        idx = info.bases.index(t_node.qualname)
                        search_bases = info.bases[idx + 1:]
                    else:
                        base_info = self.classes.get(t_node.qualname)
                        search_bases = list(base_info.bases) if base_info else []
        hits: list[str] = []
        candidates: list[str] = []
        visited: set[str] = {class_qualname}
        for base in search_bases:
            nid, cands = self._lookup_method(base, rest[0], visited=set(visited))
            if nid:
                hits.append(nid)
            candidates.extend(cands)
        distinct = sorted(set(hits))
        if len(distinct) == 1:
            res = self._resolve_instance_tail(distinct[0], rest)
            if res.kind == "ok":
                res.method = "super_resolution"
            return res
        if len(distinct) > 1 or candidates:
            return Candidate(None, "ambiguous_method",
                             candidates=sorted(set(distinct or candidates))[:8])
        return Candidate(None, "unresolved_method")

    def _resolve_instance_chain(self, class_qualname: str, rest: list[str],
                                *, module_name: str = "") -> Candidate:
        if not rest:
            return Candidate(self.classes[class_qualname].node_id
                             if class_qualname in self.classes else None, "ok")
        node_id, candidates = self._lookup_method(class_qualname, rest[0])
        if node_id is None:
            if candidates:
                return Candidate(None, "ambiguous_method", candidates=candidates)
            if len(rest) >= 2:
                attr_cand = self._resolve_instance_attr_chain(class_qualname, rest[0], rest[1:],
                                                              module_name=module_name)
                if attr_cand is not None:
                    return attr_cand
            # ``self.<attr>.<method>()``: an instance attribute whose type is not
            # tracked. This is a local receiver, not a repository dependency.
            return Candidate(None, "instance_attribute")
        return self._resolve_instance_tail(node_id, rest)

    def _resolve_instance_attr_chain(self, class_qualname: str, attr: str, tail: list[str],
                                     *, module_name: str = "") -> Candidate | None:
        entries, ann, owner_mod = self._lookup_class_attr(class_qualname, attr)
        mod = module_name or owner_mod
        if entries and not any(e.get("kind") == "unknown" for e in entries):
            resolved: list[tuple[str, Candidate]] = []
            for entry in entries:
                rhs = entry.get("parts") or []
                if rhs:
                    resolved.append((entry.get("kind", "name"), self._resolve(rhs, mod, set(), None)))
            if resolved and all(t.kind == "ok" and t.node_id for _, t in resolved):
                distinct = sorted({(k, t.node_id) for k, t in resolved if t.node_id})
                if len(distinct) == 1:
                    applied = self._apply_alias_target(distinct[0][0], distinct[0][1], tail)
                    if applied.kind == "ok":
                        applied.method = "instance_attr_resolution"
                    return applied
                cands: list[str] = []
                for k, nid in distinct:
                    applied = self._apply_alias_target(k, nid, tail)
                    if applied.kind == "ok" and applied.node_id:
                        cands.append(applied.node_id)
                return Candidate(None, "unresolved", "ambiguous_receiver",
                                 candidates=sorted(set(cands))[:8])
        if ann:
            type_cand = self._resolve_type_name(ann, mod)
            if type_cand is not None and type_cand.kind == "ok" and type_cand.node_id:
                node = self.graph.nodes.get(type_cand.node_id)
                if node is not None and node.kind is NodeKind.CLASS:
                    res = self._resolve_instance_chain(node.qualname, tail, module_name=mod)
                    if res.kind == "ok":
                        res.resolution = Resolution.INFERRED
                        res.confidence = Confidence.HEURISTIC
                        res.method = "type_annotation"
                        res.note = "instance attribute type derived from annotation; runtime type may differ"
                        return res
                    if res.reason == "ambiguous_method":
                        return res
        return None

    def _lookup_class_attr(self, class_qualname: str, attr: str,
                           visited: set[str] | None = None) -> tuple[list[dict[str, Any]], str | None, str]:
        visited = visited or set()
        if class_qualname in visited:
            return [], None, ""
        visited.add(class_qualname)
        info = self.classes.get(class_qualname)
        if info is None:
            return [], None, ""
        entries = info.attr_assignments.get(attr, [])
        ann = info.attr_annotations.get(attr)
        if entries or ann:
            return entries, ann, info.module
        for base in info.bases:
            b_entries, b_ann, b_mod = self._lookup_class_attr(base, attr, visited)
            if b_entries or b_ann:
                return b_entries, b_ann, b_mod
        return [], None, info.module

    def _resolve_class_chain(self, class_qualname: str, rest: list[str]) -> Candidate:
        if not rest:
            info = self.classes.get(class_qualname)
            return Candidate(info.node_id, "ok") if info else Candidate(None, "unresolved")
        node_id, candidates = self._lookup_method(class_qualname, rest[0])
        if node_id is None:
            return Candidate(None, "unresolved_method" if not candidates else "ambiguous_method",
                             candidates=candidates)
        return self._resolve_instance_tail(node_id, rest)

    def _resolve_instance_tail(self, node_id: str, rest: list[str]) -> Candidate:
        if len(rest) > 1:
            return Candidate(None, "unresolved", "chained_attribute_on_instance")
        return Candidate(node_id, "ok")

    def _lookup_method(self, class_qualname: str, name: str,
                       visited: set[str] | None = None) -> tuple[str | None, list[str]]:
        visited = visited or set()
        if class_qualname in visited:
            return None, []
        visited.add(class_qualname)
        info = self.classes.get(class_qualname)
        if info is None:
            return None, []
        if name in info.methods:
            return info.methods[name], []
        hits: list[str] = []
        candidates: list[str] = []
        for base in info.bases:
            base_info = self.classes.get(base)
            if base_info is None:
                continue
            if name in base_info.methods:
                hits.append(base_info.methods[name])
            else:
                nested_id, nested_candidates = self._lookup_method(base, name, visited)
                if nested_id:
                    hits.append(nested_id)
                candidates.extend(nested_candidates)
        distinct = sorted(set(hits))
        if len(distinct) == 1:
            return distinct[0], []
        if len(distinct) > 1:
            return None, distinct
        return None, sorted(set(candidates))

    def _candidates(self, name: str) -> list[str]:
        return sorted(set(self._by_short_name.get(name, ())))[:8]

    # ------------------------------------------------------------------
    # Coverage
    # ------------------------------------------------------------------
    def _finish_coverage(self, facts: list[FileFacts]) -> None:
        if not self.coverage:
            self.coverage = {}
        resolved_edges = sum(1 for e in self.graph.edges.values()
                             if e.resolution is Resolution.RESOLVED)
        inferred_edges = sum(1 for e in self.graph.edges.values()
                             if e.resolution is Resolution.INFERRED)
        declared_edges = sum(1 for e in self.graph.edges.values()
                             if e.resolution is Resolution.DECLARED)
        by_category: dict[str, int] = {}
        blocking_count = 0
        for record in self.unresolved:
            by_category[record["category"]] = by_category.get(record["category"], 0) + 1
            if record.get("blocking", True):
                blocking_count += 1
        attempted = int(self.coverage.get("call_sites", 0))
        resolved_calls = int(self.coverage.get("call_edges", 0))
        builtin_calls = int(self.coverage.get("call_builtin", 0))
        external_calls = int(self.coverage.get("call_external", 0))
        info_calls = int(self.coverage.get("call_unresolved_informational", 0))
        unresolved_calls = max(0, attempted - resolved_calls)
        self.coverage.update(
            {
                "python_files": sum(1 for f in facts if getattr(f, "language", "python") == "python"),
                "typescript_files": sum(1 for f in facts if getattr(f, "language", "") == "typescript"),
                "javascript_files": sum(1 for f in facts if getattr(f, "language", "") == "javascript"),
                "parsed_ok": sum(1 for f in facts if f.status == "ok"),
                "parse_failed": sum(1 for f in facts if f.status != "ok"),
                "files_classification": dict(sorted(self.snapshot.stats.items())),
                "unresolved_calls": unresolved_calls,
                "unresolved_by_category": dict(sorted(by_category.items())),
                "unresolved_total": len(self.unresolved) + self._unresolved_overflow,
                "unresolved_blocking": blocking_count,
                "unresolved_records_truncated": self._unresolved_overflow,
                "edges": {
                    "resolved": resolved_edges,
                    "inferred": inferred_edges,
                    "declared": declared_edges,
                    "total": len(self.graph.edges),
                },
                "adapters": self._adapter_coverage(),
            }
        )
        if attempted:
            self.coverage["call_resolution_rate"] = round(resolved_calls / attempted, 4)
            denominator = max(1, attempted - info_calls)
            self.coverage["call_resolution_rate_excluding_local_receivers"] = round(
                resolved_calls / denominator, 4)
            internal_denom = max(1, attempted - builtin_calls - external_calls - info_calls)
            self.coverage["call_resolution_rate_internal"] = round(
                resolved_calls / internal_denom, 4)
        else:
            self.coverage["call_resolution_rate"] = None
            self.coverage["call_resolution_rate_excluding_local_receivers"] = None
            self.coverage["call_resolution_rate_internal"] = None

    def _adapter_coverage(self) -> dict[str, Any]:
        from .adapters import DEFAULT_ADAPTER_REGISTRY

        probes = DEFAULT_ADAPTER_REGISTRY.probe_all()
        return {
            lang: {
                "adapter_name": entry["capability"]["adapter_name"],
                "adapter_version": entry["capability"]["adapter_version"],
                "cache_schema_version": entry["capability"]["cache_schema_version"],
                "status": entry["availability"]["status"],
                "available": entry["availability"]["available"],
            }
            for lang, entry in sorted(probes.items())
        }


def _join_route_path(prefix: str, route_path: str) -> str:
    if not prefix:
        return route_path
    clean_prefix = "/" + prefix.strip("/") if prefix.strip("/") else ""
    clean_route = route_path if route_path.startswith("/") else "/" + route_path
    if clean_route == "/":
        return clean_prefix or "/"
    return f"{clean_prefix}{clean_route}"


def _path_of(url: str) -> str:
    from urllib.parse import urlsplit

    if "://" in url:
        path = urlsplit(url).path or "/"
    else:
        path = url.split("?")[0]
    if not path.startswith("/"):
        path = "/" + path
    return path.rstrip("/") or "/"
