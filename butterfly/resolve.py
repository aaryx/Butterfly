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
    "constant": NodeKind.CONSTANT,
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


@dataclass
class ModuleInfo:
    name: str
    path: str
    facts: FileFacts
    is_package: bool
    node_id: str = ""
    top_symbols: dict[str, str] = field(default_factory=dict)
    bindings: dict[str, Binding] = field(default_factory=dict)


@dataclass
class Candidate:
    node_id: str | None
    kind: str  # ok | builtin | external | unresolved
    reason: str = ""
    candidates: list[str] = field(default_factory=list)


@dataclass
class BuildResult:
    graph: Graph
    facts: list[FileFacts]
    coverage: dict[str, Any]
    unresolved: list[dict[str, Any]]
    diagnostics: list[dict[str, Any]]
    parse_errors: list[dict[str, Any]]


def build_graph(
    snapshot: Snapshot,
    *,
    workflows: list[Any] | None = None,
    max_unresolved: int = MAX_UNRESOLVED,
    fact_provider: Any = None,
) -> BuildResult:
    """Build a snapshot graph.

    ``fact_provider`` is an optional ``(entry, module, text) -> FileFacts`` callable
    used by the cache. It may only affect *speed*: the provider must return the
    same facts a fresh extraction would, so graph output stays canonical.
    """
    builder = _Builder(snapshot, workflows or [], max_unresolved, fact_provider)
    return builder.build()


class _Builder:
    def __init__(self, snapshot: Snapshot, workflows: list[Any], max_unresolved: int,
                 fact_provider: Any = None) -> None:
        self.snapshot = snapshot
        self.fact_provider = fact_provider
        self.graph = Graph(snapshot.snapshot_id, snapshot.label)
        self.workflows = workflows
        self.max_unresolved = max_unresolved
        self.modules: dict[str, ModuleInfo] = {}
        self.classes: dict[str, ClassInfo] = {}
        self._by_qualname: dict[str, str] = {}
        self._facts_by_qualname: dict[str, SymbolFact] = {}
        self.unresolved: list[dict[str, Any]] = []
        self.diagnostics: list[dict[str, Any]] = []
        self.parse_errors: list[dict[str, Any]] = []
        self.coverage: dict[str, Any] = {}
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
        facts = self._extract_python()
        self._create_modules(facts)
        self._create_symbols()
        self._resolve_imports()
        self._resolve_bases()
        self._create_endpoints()
        self._resolve_calls(facts)
        self._resolve_reads(facts)
        self._apply_env_reads(facts)
        self._apply_sql(facts)
        self._apply_openapi()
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
    def _create_modules(self, facts: list[FileFacts]) -> None:
        for fact in facts:
            node_id = self._add_node(NodeKind.MODULE, fact.module, fact.path, 1,
                                     meta={"language": "python", "is_package": fact.is_package,
                                           "is_test_file": fact.is_test_file})
            self.modules[fact.module] = ModuleInfo(
                name=fact.module,
                path=fact.path,
                facts=fact,
                is_package=fact.is_package,
                node_id=node_id,
            )
            self._by_qualname[fact.module] = node_id

    def _create_symbols(self) -> None:
        for module in self.modules.values():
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
                self._facts_by_qualname[fact.qualname] = fact
                if fact.kind == "class":
                    self.classes[fact.qualname] = ClassInfo(
                        qualname=fact.qualname,
                        node_id=node_id,
                        module=module.name,
                        path=module.path,
                        bases_text=list(fact.bases),
                    )
                if fact.kind == "method" and fact.enclosing_class:
                    info = self.classes.get(fact.enclosing_class)
                    if info is None:
                        info = ClassInfo(
                            qualname=fact.enclosing_class,
                            node_id=self._by_qualname.get(fact.enclosing_class, module.node_id),
                            module=module.name,
                            path=module.path,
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
        for module in self.modules.values():
            for import_fact in module.facts.imports:
                if import_fact.module is None:
                    for name, alias in import_fact.names:
                        binding_name = (alias or name).split(".")[0]
                        target = name
                        module_info = self.modules.get(target)
                        if module_info is None and target.split(".")[0] in self._project_roots():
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
                            self._add_edge(module.node_id, module_info.node_id, EdgeKind.IMPORTS,
                                           path=module.path, line=import_fact.lineno,
                                           method=EXTERNAL_IMPORT_METHOD)
                            module.bindings[binding_name] = Binding("module", module_info.name)
                        else:
                            external = self._external_node(target.split(".")[0])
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
                        expression=f"from {'.' * import_fact.level}{import_fact.module} import ...",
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
                    binding_name = alias or name
                    if target_info is not None and name in target_info.top_symbols:
                        module.bindings[binding_name] = Binding(
                            "symbol", f"{target_info.name}.{name}")
                        continue
                    submodule = f"{target_module}.{name}"
                    if submodule in self.modules:
                        module.bindings[binding_name] = Binding("module", submodule)
                        continue
                    if target_info is None:
                        module.bindings[binding_name] = Binding("external", f"{target_module}.{name}")
                        continue
                    self._record_unresolved(
                        path=module.path, line=import_fact.lineno,
                        expression=f"from {target_module} import {name}",
                        category="unresolved_import_symbol",
                        reason="module resolved but exported name is not defined in it",
                        enclosing=module.name,
                    )
                    module.bindings[binding_name] = Binding("unresolved",
                                                            f"{target_module}.{name}")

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
                        and decorator.parts[0] in pyextract.SUBSCRIBE_ROOTS and decorator.args:
                    event_id = self._add_node(NodeKind.EVENT, decorator.args[0],
                                              meta={"kind": "event"})
                    handler = self._by_qualname.get(decorator.enclosing)
                    self._add_edge(handler, event_id, EdgeKind.SUBSCRIBES, path=module.path,
                                   line=decorator.lineno,
                                   method="event_subscribe_decorator")
                    continue
                if not decorator.parts or decorator.parts[-1] not in pyextract.ROUTE_METHODS:
                    continue
                path = next((a for a in decorator.args if a.startswith("/")), None)
                if path is None:
                    continue
                method = decorator.parts[-1]
                if method in ("route", "api_route", "websocket"):
                    declared = decorator.keywords.get("methods")
                    if isinstance(declared, list) and declared:
                        method = str(declared[0]).lower()
                    else:
                        method = "get"
                qualname = endpoint_qualname(method, path)
                endpoint_id = self._add_node(
                    NodeKind.ENDPOINT, qualname, module.path, decorator.lineno,
                    meta={"framework": decorator.parts[0], "source": "route_decorator"},
                )
                handler = self._by_qualname.get(decorator.enclosing)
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
            for operation in operations.values():
                endpoint_id = self._add_node(
                    NodeKind.ENDPOINT, operation.qualname, entry.rel_path, 0,
                    meta={"declared_in_openapi": entry.rel_path},
                )
                self.coverage.setdefault("openapi_operations", 0)
                self.coverage["openapi_operations"] += 1

    # -- calls ----------------------------------------------------------
    def _resolve_calls(self, facts: list[FileFacts]) -> None:
        attempted = 0
        resolved = 0
        for fact in facts:
            module = self.modules.get(fact.module)
            if module is None:
                continue
            for call in fact.calls:
                attempted += 1
                src = self._src_node(fact, call.enclosing)
                if self._handle_framework_call(call, fact, module, src, "call"):
                    resolved += 1
                    continue
                result = self._resolve(call.parts, fact.module, set(call.local_names),
                                       call.enclosing_class)
                if result.kind == "ok" and result.node_id:
                    kind = EdgeKind.TESTS if self._is_test_symbol(call.enclosing) else EdgeKind.CALLS
                    self._add_edge(src, result.node_id, kind, path=fact.path, line=call.lineno,
                                   method="call_resolution")
                    resolved += 1
                elif result.kind in ("builtin",):
                    continue
                elif result.kind == "external":
                    continue
                else:
                    category = result.reason or result.kind
                    informational = category in _INFORMATIONAL_CATEGORIES
                    self._record_unresolved(
                        path=fact.path, line=call.lineno,
                        expression=".".join(call.parts) + "()",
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

    def _src_node(self, fact: FileFacts, qualname: str) -> str | None:
        if qualname == fact.module:
            module = self.modules.get(fact.module)
            return module.node_id if module else None
        return self._by_qualname.get(qualname)

    def _is_test_symbol(self, qualname: str) -> bool:
        fact = self._facts_by_qualname.get(qualname)
        return bool(fact and fact.kind == "test")

    def _handle_framework_call(self, call: CallFact, fact: FileFacts, module: ModuleInfo,
                               src: str | None, origin: str) -> bool:
        parts = call.parts
        if not parts:
            return False
        root = parts[0]
        last = parts[-1]
        strings = call.positional_strings

        # Events: publisher / subscriber helpers on well-known roots.
        if root in pyextract.PUBLISH_ROOTS and last in pyextract.PUBLISH_NAMES and strings:
            event_id = self._add_node(NodeKind.EVENT, strings[0], meta={"kind": "event"})
            self._add_edge(src, event_id, EdgeKind.PUBLISHES, path=fact.path, line=call.lineno,
                           method="event_publish_call")
            return True
        if root in pyextract.SUBSCRIBE_ROOTS and last in pyextract.SUBSCRIBE_NAMES and strings:
            event_id = self._add_node(NodeKind.EVENT, strings[0], meta={"kind": "event"})
            self._add_edge(src, event_id, EdgeKind.SUBSCRIBES, path=fact.path, line=call.lineno,
                           method="event_subscribe_call")
            return True

        # Dynamic loading constructs: never guessed, always reported.
        if last == "import_module" or root == "importlib":
            self._record_unresolved(
                path=fact.path, line=call.lineno, expression=".".join(parts) + "()",
                category="dynamic_import",
                reason="module name is computed at runtime",
                enclosing=call.enclosing,
                effect="imported code and its dependencies are unknown",
            )
            return True
        if parts == ["getattr"] or parts[-1] == "getattr":
            self._record_unresolved(
                path=fact.path, line=call.lineno, expression="getattr(...)",
                category="dynamic_dispatch",
                reason="attribute selected at runtime by name",
                enclosing=call.enclosing,
                effect="the selected implementation cannot be confirmed statically",
            )
            return True
        if parts and parts[0] in ("__import__", "eval", "exec"):
            self._record_unresolved(
                path=fact.path, line=call.lineno, expression=".".join(parts) + "()",
                category="dynamic_code",
                reason="code or import evaluated at runtime",
                enclosing=call.enclosing,
                effect="no static dependency can be established",
            )
            return True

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
                return True
            if url:
                path = _path_of(url)
                target_method = last.upper()
                qualname = endpoint_qualname(target_method, path)
                from .model import make_node_id

                endpoint_id = make_node_id(NodeKind.ENDPOINT, qualname)
                if endpoint_id in self.graph.nodes:
                    self._add_edge(src, endpoint_id, EdgeKind.CONSUMES_API, path=fact.path,
                                   line=call.lineno, method="literal_url_match",
                                   resolution=Resolution.INFERRED,
                                   confidence=Confidence.HEURISTIC,
                                   note="matched by literal URL path; runtime routing may differ")
                    return True
                self._record_unresolved(
                    path=fact.path, line=call.lineno, expression=".".join(parts) + "()",
                    category="unmatched_api_consumer",
                    reason=f"no declared operation matches {target_method} {path}",
                    enclosing=call.enclosing,
                    effect="consumer relationship not established",
                )
                return True
        return False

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
                result = self._resolve(read.parts, fact.module, set(read.local_names),
                                       read.enclosing_class)
                if result.kind != "ok" or not result.node_id:
                    continue
                node = self.graph.nodes.get(result.node_id)
                if node is None or node.kind in (NodeKind.MODULE, NodeKind.EXTERNAL):
                    continue
                kind = EdgeKind.TESTS if self._is_test_symbol(read.enclosing) else EdgeKind.REFERENCES
                src = self._src_node(fact, read.enclosing)
                if self._add_edge(src, result.node_id, kind, path=fact.path, line=read.lineno,
                                  method="name_resolution"):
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
            keys = parse_config_keys(self.snapshot.text(entry.rel_path), entry.language or "")
            for key in keys:
                self._add_node(NodeKind.CONFIG_KEY, key.lstrip("."),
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
                 enclosing_class: str | None) -> Candidate:
        if not parts:
            return Candidate(None, "unresolved", "empty_name")
        module = self.modules.get(module_name)
        root = parts[0]
        # ``self`` and ``cls`` are parameters, but they are not ordinary locals:
        # method ownership is resolvable through the enclosing class.
        if root == "self" and enclosing_class:
            return self._resolve_instance_chain(enclosing_class, parts[1:])
        if root == "cls" and enclosing_class:
            return self._resolve_class_chain(enclosing_class, parts[1:])
        if root in local_names:
            return Candidate(None, "unresolved", "local_binding")
        if len(parts) == 1:
            name = parts[0]
            if module and name in module.top_symbols:
                return Candidate(module.top_symbols[name], "ok")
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
            return Candidate(None, "unresolved", "unknown_name",
                             candidates=self._candidates(name))
        # Attribute chain
        if root in ("self", "cls") and enclosing_class:
            return self._resolve_instance_chain(enclosing_class, parts[1:])
        if module is not None and root in module.top_symbols:
            base_node = module.top_symbols[root]
            node = self.graph.nodes.get(base_node)
            if node is not None and node.kind is NodeKind.CLASS:
                return self._resolve_class_chain(node.qualname, parts[1:])
            return Candidate(None, "unresolved", "attribute_on_non_class")
        binding = module.bindings.get(root) if module else None
        if binding is not None:
            if binding.kind == "module":
                target = self.modules.get(binding.target)
                if target is None:
                    return Candidate(None, "external")
                if len(parts) == 2:
                    node_id = target.top_symbols.get(parts[1])
                    if node_id:
                        return Candidate(node_id, "ok")
                    if f"{target.name}.{parts[1]}" in self.modules:
                        return Candidate(self.modules[f"{target.name}.{parts[1]}"].node_id, "ok")
                    return Candidate(None, "unresolved_attribute",
                                     candidates=self._candidates(parts[-1]))
                if len(parts) == 3:
                    class_id = target.top_symbols.get(parts[1])
                    class_node = self.graph.nodes.get(class_id) if class_id else None
                    if class_node is not None and class_node.kind is NodeKind.CLASS:
                        return self._resolve_class_chain(class_node.qualname, parts[2:])
                qualified = f"{binding.target}.{'.'.join(parts[1:])}"
                if qualified in self._by_qualname:
                    return Candidate(self._by_qualname[qualified], "ok")
                return Candidate(None, "unresolved_attribute", candidates=self._candidates(parts[-1]))
            if binding.kind == "symbol":
                node = self.graph.nodes.get(self._by_qualname.get(binding.target, ""))
                if node is not None and node.kind is NodeKind.CLASS:
                    return self._resolve_class_chain(node.qualname, parts[1:])
                return Candidate(None, "unresolved", "attribute_on_non_class")
            if binding.kind == "external":
                return Candidate(None, "external")
            return Candidate(None, "unresolved", "unresolved_import_symbol")
        return Candidate(None, "unknown_base", candidates=self._candidates(parts[-1]))

    def _resolve_instance_chain(self, class_qualname: str, rest: list[str]) -> Candidate:
        if not rest:
            return Candidate(self.classes[class_qualname].node_id
                             if class_qualname in self.classes else None, "ok")
        node_id, candidates = self._lookup_method(class_qualname, rest[0])
        if node_id is None:
            if candidates:
                return Candidate(None, "ambiguous_method", candidates=candidates)
            # ``self.<attr>.<method>()``: an instance attribute whose type is not
            # tracked. This is a local receiver, not a repository dependency.
            return Candidate(None, "instance_attribute")
        return self._resolve_instance_tail(node_id, rest)
        if len(rest) > 1:
            return Candidate(None, "unresolved", "chained_attribute_on_instance")
        return Candidate(node_id, "ok")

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
        matches = [
            node_id for qualname, node_id in self._by_qualname.items()
            if qualname.split(".")[-1] == name
        ]
        return sorted(set(matches))[:8]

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
        unresolved_calls = max(0, attempted - resolved_calls)
        self.coverage.update(
            {
                "python_files": len(facts),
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
            }
        )
        if attempted:
            self.coverage["call_resolution_rate"] = round(resolved_calls / attempted, 4)
            informational = sum(
                1 for r in self.unresolved if not r.get("blocking", True))
            denominator = max(1, attempted - informational)
            self.coverage["call_resolution_rate_excluding_local_receivers"] = round(
                resolved_calls / denominator, 4)
        else:
            self.coverage["call_resolution_rate"] = None
            self.coverage["call_resolution_rate_excluding_local_receivers"] = None


def _path_of(url: str) -> str:
    from urllib.parse import urlsplit

    if "://" in url:
        path = urlsplit(url).path or "/"
    else:
        path = url.split("?")[0]
    if not path.startswith("/"):
        path = "/" + path
    return path.rstrip("/") or "/"
