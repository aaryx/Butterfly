"""Language-independent Intermediate Representation (IR) and Adapter Contract.

Every source-language analyzer implements :class:`LanguageAdapter` with a
strict, versioned :class:`AdapterCapability` declaration:

* Capability metadata declares language identity, supported versions, file
  extensions, parser/backend identity, supported edge relations, explicit
  limitations, external runtime dependencies, resource budgets, and cache
  schema versioning.
* Optional backends report availability honestly via :meth:`probe`. Missing
  backends degrade cleanly to explicit ``PARTIAL`` / ``unsupported_backend``
  diagnostics rather than guessing edges or failing silently.
* Language-neutral IR (:class:`IRModule` and typed children) preserves language
  and optional service/namespace scope cleanly across Python, TypeScript/JS,
  SQL, and contract sources.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Protocol, runtime_checkable

from . import ADAPTER_VERSION
from .model import EdgeKind
from .pyextract import (
    CallFact,
    DecoratorFact,
    EnvReadFact,
    FileFacts,
    ImportFact,
    ReadFact,
    SqlFact,
    SymbolFact,
)

IR_SCHEMA_VERSION = 1

VALID_RELATION_NAMES: frozenset[str] = frozenset(kind.value for kind in EdgeKind)


@dataclass(frozen=True)
class AdapterCapability:
    """Versioned contract declaring what an analysis adapter can and cannot do."""

    language: str
    adapter_name: str
    adapter_version: str
    supported_versions: tuple[str, ...]
    extensions: tuple[str, ...]
    parser: str
    semantic_backend: str
    supported_relations: tuple[str, ...]
    limitations: tuple[str, ...]
    required_dependencies: tuple[str, ...] = ()
    resource_budgets: dict[str, int] = field(
        default_factory=lambda: {"max_file_bytes": 1_048_576, "timeout_ms": 15_000, "max_output_bytes": 8_388_608}
    )
    cache_schema_version: str = "1"
    optional_backend: bool = False

    def validate(self) -> None:
        if not self.language or self.language != self.language.strip().lower():
            raise ValueError(f"invalid adapter language identifier: {self.language!r}")
        if not self.adapter_name or not self.adapter_version:
            raise ValueError("adapter_name and adapter_version must be non-empty")
        if not self.parser or not self.semantic_backend:
            raise ValueError("parser and semantic_backend must be non-empty")
        if not self.extensions:
            raise ValueError(f"adapter {self.adapter_name} must declare at least one extension")
        bad_rels = sorted(set(self.supported_relations) - VALID_RELATION_NAMES)
        if bad_rels:
            raise ValueError(f"unknown supported_relations for {self.adapter_name}: {bad_rels}")
        for key in ("max_file_bytes", "timeout_ms", "max_output_bytes"):
            val = self.resource_budgets.get(key)
            if not isinstance(val, int) or val <= 0:
                raise ValueError(f"resource_budgets[{key!r}] must be a positive integer")

    def to_dict(self) -> dict[str, Any]:
        return {
            "language": self.language,
            "adapter_name": self.adapter_name,
            "adapter_version": self.adapter_version,
            "supported_versions": list(self.supported_versions),
            "extensions": list(self.extensions),
            "parser": self.parser,
            "semantic_backend": self.semantic_backend,
            "supported_relations": list(self.supported_relations),
            "limitations": list(self.limitations),
            "required_dependencies": list(self.required_dependencies),
            "resource_budgets": dict(self.resource_budgets),
            "cache_schema_version": self.cache_schema_version,
            "optional_backend": self.optional_backend,
        }


@dataclass(frozen=True)
class AdapterAvailability:
    """Honest runtime probe outcome for an adapter backend."""

    language: str
    available: bool
    status: str  # ready | degraded | unavailable
    backend_version: str | None = None
    reason: str = ""
    missing_dependencies: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "language": self.language,
            "available": self.available,
            "status": self.status,
            "backend_version": self.backend_version,
            "reason": self.reason,
            "missing_dependencies": list(self.missing_dependencies),
        }


# ---------------------------------------------------------------------------
# Language-neutral IR
# ---------------------------------------------------------------------------


@dataclass
class IRSymbol:
    qualname: str
    name: str
    kind: str  # function | method | class | interface | type_alias | constant | test | namespace
    language: str
    lineno: int
    end_lineno: int
    parent: str | None = None
    enclosing_class: str | None = None
    is_async: bool = False
    exported: bool = True
    decorators: list[str] = field(default_factory=list)
    params: list[str] = field(default_factory=list)
    returns: str | None = None
    hashes: dict[str, str] = field(default_factory=dict)
    docstring_hash: str | None = None
    bases: list[str] = field(default_factory=list)
    members: list[dict[str, str]] = field(default_factory=list)
    service_scope: dict[str, str] = field(default_factory=dict)


@dataclass
class IRImport:
    source: str
    resolved_module: str | None
    level: int
    names: list[list[str | None]]
    lineno: int
    local: bool = False
    import_kind: str = "module_import"


@dataclass
class IRExport:
    name: str
    target: str
    source: str | None
    lineno: int
    is_default: bool = False
    is_reexport: bool = False


@dataclass
class IRCall:
    enclosing: str
    enclosing_class: str | None
    parts: list[str]
    lineno: int
    local_names: list[str]
    positional_strings: list[str]
    n_args: int
    keywords: list[str]
    outer_locals: list[str] = field(default_factory=list)
    receiver_call: list[str] = field(default_factory=list)
    conditional_targets: list[dict[str, Any]] = field(default_factory=list)
    kw_strings: dict[str, str] = field(default_factory=dict)
    http_hint: dict[str, Any] = field(default_factory=dict)
    resolved_target: dict[str, Any] = field(default_factory=dict)


@dataclass
class IRTypeRef:
    enclosing: str
    symbol: str
    type_name: str
    lineno: int
    role: str = "reference"  # param | return | variable | heritage | field


@dataclass
class IRReference:
    enclosing: str
    enclosing_class: str | None
    parts: list[str]
    lineno: int
    local_names: list[str]
    outer_locals: list[str] = field(default_factory=list)
    access_kind: str = "read"


@dataclass
class IRUnresolved:
    path: str
    line: int
    expression: str
    category: str
    reason: str
    enclosing: str
    candidates: list[str] = field(default_factory=list)
    blocking: bool = True


@dataclass
class IRModule:
    """Language-neutral file extraction payload (IR schema v1)."""

    path: str
    module: str
    language: str
    status: str  # ok | parse_error | unsupported_backend
    content_hash: str
    error: str | None = None
    is_package: bool = False
    is_test_file: bool = False
    symbols: list[IRSymbol] = field(default_factory=list)
    imports: list[IRImport] = field(default_factory=list)
    exports: list[IRExport] = field(default_factory=list)
    calls: list[IRCall] = field(default_factory=list)
    type_refs: list[IRTypeRef] = field(default_factory=list)
    references: list[IRReference] = field(default_factory=list)
    decorators: list[dict[str, Any]] = field(default_factory=list)
    sql: list[dict[str, Any]] = field(default_factory=list)
    env_reads: list[dict[str, Any]] = field(default_factory=list)
    config_declarations: list[list[object]] = field(default_factory=list)
    unresolved: list[IRUnresolved] = field(default_factory=list)
    module_hash: str = ""
    diagnostics: list[str] = field(default_factory=list)
    all_exports: list[str] | None = None
    scope_bindings: dict[str, dict[str, Any]] = field(default_factory=dict)
    class_attributes: dict[str, dict[str, Any]] = field(default_factory=dict)
    router_prefixes: dict[str, str] = field(default_factory=dict)
    event_namespaces: dict[str, str] = field(default_factory=dict)
    service_metadata: dict[str, str] = field(default_factory=dict)
    schema_version: int = IR_SCHEMA_VERSION
    adapter_version: str = ADAPTER_VERSION

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def ir_from_python_facts(facts: FileFacts) -> IRModule:
    """Project Python ``FileFacts`` into language-neutral ``IRModule``."""
    symbols = [
        IRSymbol(
            qualname=s.qualname,
            name=s.name,
            kind=s.kind,
            language=getattr(facts, "language", "python"),
            lineno=s.lineno,
            end_lineno=s.end_lineno,
            parent=s.parent,
            enclosing_class=s.enclosing_class,
            is_async=s.is_async,
            exported=s.is_public,
            decorators=list(s.decorators),
            params=list(s.params),
            returns=s.returns,
            hashes=dict(s.hashes),
            docstring_hash=s.docstring_hash,
            bases=list(s.bases),
        )
        for s in facts.symbols
    ]
    imports = [
        IRImport(
            source=i.module or "",
            resolved_module=i.module,
            level=i.level,
            names=[list(pair) for pair in i.names],
            lineno=i.lineno,
            local=i.local,
            import_kind="python_import",
        )
        for i in facts.imports
    ]
    calls = [
        IRCall(
            enclosing=c.enclosing,
            enclosing_class=c.enclosing_class,
            parts=list(c.parts),
            lineno=c.lineno,
            local_names=list(c.local_names),
            positional_strings=list(c.positional_strings),
            n_args=c.n_args,
            keywords=list(c.keywords),
            outer_locals=list(c.outer_locals),
            receiver_call=list(c.receiver_call),
            conditional_targets=list(c.conditional_targets),
            kw_strings=dict(c.kw_strings),
            http_hint=dict(getattr(c, "http_hint", {})),
        )
        for c in facts.calls
    ]
    refs = [
        IRReference(
            enclosing=r.enclosing,
            enclosing_class=r.enclosing_class,
            parts=list(r.parts),
            lineno=r.lineno,
            local_names=list(r.local_names),
            outer_locals=list(r.outer_locals),
            access_kind="read",
        )
        for r in facts.reads
    ]
    exports = [
        IRExport(name=name, target=name, source=None, lineno=0)
        for name in (facts.all_exports or [])
    ]
    return IRModule(
        path=facts.path,
        module=facts.module,
        language=getattr(facts, "language", "python"),
        status=facts.status,
        content_hash=facts.content_hash,
        error=facts.error,
        is_package=facts.is_package,
        is_test_file=facts.is_test_file,
        symbols=symbols,
        imports=imports,
        exports=exports,
        calls=calls,
        references=refs,
        decorators=[asdict(d) for d in facts.decorators],
        sql=[asdict(s) for s in facts.sql],
        env_reads=[asdict(e) for e in facts.env_reads],
        config_declarations=[list(c) for c in facts.config_declarations],
        module_hash=facts.module_hash,
        diagnostics=list(facts.diagnostics),
        all_exports=list(facts.all_exports) if facts.all_exports is not None else None,
        scope_bindings=dict(facts.scope_bindings),
        class_attributes=dict(facts.class_attributes),
        router_prefixes=dict(facts.router_prefixes),
        event_namespaces=dict(facts.event_namespaces),
        service_metadata=dict(getattr(facts, "service_metadata", {})),
    )


def ir_to_file_facts(ir: IRModule) -> FileFacts:
    """Lower a language-neutral ``IRModule`` into resolver-ready ``FileFacts``."""
    facts = FileFacts(
        path=ir.path,
        module=ir.module,
        status=ir.status,
        content_hash=ir.content_hash,
        error=ir.error,
        is_package=ir.is_package,
        is_test_file=ir.is_test_file,
        module_hash=ir.module_hash,
        diagnostics=list(ir.diagnostics),
        all_exports=list(ir.all_exports) if ir.all_exports is not None else None,
        scope_bindings=dict(ir.scope_bindings),
        class_attributes=dict(ir.class_attributes),
        router_prefixes=dict(ir.router_prefixes),
        event_namespaces=dict(ir.event_namespaces),
        language=ir.language,
        exports=[asdict(e) for e in ir.exports],
        unresolved=[asdict(u) for u in ir.unresolved],
        type_refs=[asdict(t) for t in ir.type_refs],
        service_metadata=dict(ir.service_metadata),
    )
    facts.symbols = [
        SymbolFact(
            qualname=s.qualname,
            name=s.name,
            kind=s.kind,
            lineno=s.lineno,
            end_lineno=s.end_lineno,
            parent=s.parent,
            enclosing_class=s.enclosing_class,
            is_async=s.is_async,
            decorators=list(s.decorators),
            params=list(s.params),
            returns=s.returns,
            hashes=dict(s.hashes),
            docstring_hash=s.docstring_hash,
            bases=list(s.bases),
        )
        for s in ir.symbols
    ]
    facts.imports = [
        ImportFact(
            module=i.resolved_module if i.resolved_module is not None else i.source,
            level=i.level,
            names=[list(n) for n in i.names],
            lineno=i.lineno,
            local=i.local,
        )
        for i in ir.imports
    ]
    facts.calls = [
        CallFact(
            enclosing=c.enclosing,
            enclosing_class=c.enclosing_class,
            parts=list(c.parts),
            lineno=c.lineno,
            local_names=list(c.local_names),
            positional_strings=list(c.positional_strings),
            n_args=c.n_args,
            keywords=list(c.keywords),
            outer_locals=list(c.outer_locals),
            receiver_call=list(c.receiver_call),
            conditional_targets=list(c.conditional_targets),
            kw_strings=dict(c.kw_strings),
            http_hint=dict(c.http_hint),
            resolved_target=dict(c.resolved_target),
        )
        for c in ir.calls
    ]
    facts.reads = [
        ReadFact(
            enclosing=r.enclosing,
            enclosing_class=r.enclosing_class,
            parts=list(r.parts),
            lineno=r.lineno,
            local_names=list(r.local_names),
            outer_locals=list(r.outer_locals),
        )
        for r in ir.references
    ]
    facts.decorators = [DecoratorFact(**d) for d in ir.decorators]
    facts.sql = [SqlFact(**s) for s in ir.sql]
    facts.env_reads = [EnvReadFact(**e) for e in ir.env_reads]
    facts.config_declarations = [list(c) for c in ir.config_declarations]
    return facts


# ---------------------------------------------------------------------------
# Adapter Protocol + Built-in Python & Contract Adapters + Registry
# ---------------------------------------------------------------------------


@runtime_checkable
class LanguageAdapter(Protocol):
    capability: AdapterCapability

    def probe(self) -> AdapterAvailability: ...

    def extract_file(
        self,
        rel_path: str,
        module: str,
        text: str,
        content_hash: str,
        *,
        is_package: bool = False,
    ) -> IRModule: ...


class PythonAdapter:
    """Built-in Python 3.11+ stdlib AST extraction adapter."""

    capability = AdapterCapability(
        language="python",
        adapter_name="butterfly.python",
        adapter_version=ADAPTER_VERSION,
        supported_versions=("3.11", "3.12", "3.13", "3.14"),
        extensions=(".py", ".pyi"),
        parser="python.ast",
        semantic_backend="builtin-stdlib-resolver",
        supported_relations=(
            "defines",
            "imports",
            "calls",
            "references",
            "inherits",
            "exposes_api",
            "consumes_api",
            "publishes",
            "subscribes",
            "reads",
            "writes",
            "configures",
            "tests",
        ),
        limitations=(
            "no dynamic runtime evaluation or monkeypatch execution",
            "no interprocedural points-to inference across arbitrary untyped factories",
            "non-literal SQL, URLs, events, getattr, and importlib stay explicit unresolved",
        ),
        required_dependencies=(),
        cache_schema_version="1",
        optional_backend=False,
    )

    def probe(self) -> AdapterAvailability:
        import sys

        return AdapterAvailability(
            language="python",
            available=True,
            status="ready",
            backend_version=f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
            reason="stdlib ast available",
        )

    def extract_file(
        self,
        rel_path: str,
        module: str,
        text: str,
        content_hash: str,
        *,
        is_package: bool = False,
    ) -> IRModule:
        from .pyextract import extract_python

        facts = extract_python(rel_path, module, text, content_hash, is_package=is_package)
        return ir_from_python_facts(facts)


class DeclarativeAdapter:
    """Capability descriptor for declarative/contract file formats (SQL/Config/Env)."""

    def __init__(self, capability: AdapterCapability) -> None:
        capability.validate()
        self.capability = capability

    def probe(self) -> AdapterAvailability:
        return AdapterAvailability(
            language=self.capability.language,
            available=True,
            status="ready",
            backend_version="stdlib",
            reason="built-in static parser available",
        )

    def extract_file(
        self,
        rel_path: str,
        module: str,
        text: str,
        content_hash: str,
        *,
        is_package: bool = False,
    ) -> IRModule:
        return IRModule(
            path=rel_path,
            module=module,
            language=self.capability.language,
            status="ok",
            content_hash=content_hash,
            module_hash=content_hash,
            is_package=is_package,
        )


class AdapterRegistry:
    """Registry validating adapter capabilities and backend readiness."""

    def __init__(self) -> None:
        self._by_language: dict[str, LanguageAdapter] = {}
        self._by_extension: dict[str, LanguageAdapter] = {}

    def register(self, adapter: LanguageAdapter) -> None:
        cap = adapter.capability
        cap.validate()
        self._by_language[cap.language] = adapter
        for ext in cap.extensions:
            self._by_extension[ext.lower()] = adapter

    def get(self, language: str) -> LanguageAdapter | None:
        return self._by_language.get(language.lower())

    def for_extension(self, ext: str) -> LanguageAdapter | None:
        return self._by_extension.get(ext.lower())

    def registered_languages(self) -> tuple[str, ...]:
        return tuple(sorted(self._by_language))

    def probe_all(self) -> dict[str, dict[str, Any]]:
        report: dict[str, dict[str, Any]] = {}
        for lang in sorted(self._by_language):
            adapter = self._by_language[lang]
            avail = adapter.probe()
            report[lang] = {
                "capability": adapter.capability.to_dict(),
                "availability": avail.to_dict(),
            }
        return report

    def summary(self) -> dict[str, Any]:
        probes = self.probe_all()
        return {
            "ir_schema_version": IR_SCHEMA_VERSION,
            "registered": list(sorted(probes)),
            "adapters": probes,
        }


def build_default_registry() -> AdapterRegistry:
    """Construct registry of built-in adapters and honest optional probes."""
    from .tsadapter import JavaScriptAdapter, TypeScriptAdapter

    reg = AdapterRegistry()
    reg.register(PythonAdapter())
    reg.register(TypeScriptAdapter())
    reg.register(JavaScriptAdapter())
    for lang, exts, parser, rels, lims in (
        (
            "sql",
            (".sql",),
            "butterfly.contracts.sql",
            ("defines", "reads", "writes"),
            ("dialect-specific DDL outside core ANSI CREATE/ALTER/DROP/DML stays explicit unresolved",),
        ),
        (
            "config-json",
            (".json",),
            "stdlib.json",
            ("exposes_api", "configures"),
            ("OpenAPI and workflow manifests supported; arbitrary custom schemas ignored",),
        ),
        (
            "config-yaml",
            (".yaml", ".yml"),
            "butterfly.contracts.yaml_subset",
            ("exposes_api", "configures"),
            ("minimal indentation YAML subset; advanced YAML anchors not interpreted",),
        ),
        (
            "config-toml",
            (".toml",),
            "stdlib.tomllib",
            ("configures",),
            ("declarative keys extracted without code execution",),
        ),
        (
            "config-ini",
            (".ini", ".cfg"),
            "stdlib.configparser",
            ("configures",),
            ("declarative sections/keys extracted without code execution",),
        ),
        (
            "env",
            (".env",),
            "butterfly.contracts.env",
            ("configures",),
            ("key names only; secret values are never stored or echoed",),
        ),
    ):
        reg.register(
            DeclarativeAdapter(
                AdapterCapability(
                    language=lang,
                    adapter_name=f"butterfly.{lang}",
                    adapter_version=ADAPTER_VERSION,
                    supported_versions=("standard",),
                    extensions=exts,
                    parser=parser,
                    semantic_backend="builtin-contract-extractor",
                    supported_relations=rels,
                    limitations=lims,
                )
            )
        )
    return reg


class _LazyAdapterRegistry:
    """Lazy registry proxy so importing adapters/tsadapter in any order never cycles."""

    def __init__(self) -> None:
        self._inner: AdapterRegistry | None = None

    def _get(self) -> AdapterRegistry:
        if self._inner is None:
            self._inner = build_default_registry()
        return self._inner

    def __getattr__(self, name: str) -> Any:
        return getattr(self._get(), name)


DEFAULT_ADAPTER_REGISTRY: Any = _LazyAdapterRegistry()

