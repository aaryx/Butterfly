"""Python syntax extraction into facts.

This module is deliberately *syntax only*. It records what the Python grammar
states, plus the lexical facts needed for later whole-repository resolution
(import statements, call sites, local bindings). It never claims a resolved
dependency: resolution happens in :mod:`butterfly.resolve`.

Fingerprints are semantic, not textual: comments and blank lines are invisible
to the AST, so a comment-only edit produces no change at all, while every body
statement, default value, annotation and decorator participates in a hash.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from typing import Any, Iterator

from .util import sha256_text

EXECUTE_CALL_NAMES = frozenset({"execute", "executemany", "exec_driver_sql", "executescript"})
ENV_ACCESSORS = frozenset({"getenv", "get"})
PUBLISH_NAMES = frozenset({"publish", "emit", "send_event", "dispatch", "produce"})
SUBSCRIBE_NAMES = frozenset({"subscribe", "consume", "on_event", "listen", "on"})
PUBLISH_ROOTS = frozenset({"bus", "event_bus", "eventBus", "emitter", "producer", "events", "dispatcher", "publisher"})
SUBSCRIBE_ROOTS = frozenset({"bus", "event_bus", "eventBus", "emitter", "consumer", "events", "subscriber"})
HTTP_CLIENT_ROOTS = frozenset({"requests", "httpx", "client", "session", "http", "http_client"})
HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete", "head", "options"})
ROUTE_METHODS = frozenset({"get", "post", "put", "patch", "delete", "route", "api_route", "websocket"})


def _dump(node: ast.AST) -> str:
    return ast.dump(node, annotate_fields=True, include_attributes=False)


def _text(node: ast.AST) -> str:
    """Source-like text for an expression (used for base-class names)."""
    try:
        return ast.unparse(node)
    except (AttributeError, ValueError, RecursionError):  # pragma: no cover - defensive
        return _dump(node)


def _hash(payload: str) -> str:
    return sha256_text(payload)


def _strip_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
            and isinstance(body[0].value.value, str):
        return body[1:]
    return body


def _strip_docstring_hash(body: list[ast.stmt]) -> str | None:
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
            and isinstance(body[0].value.value, str):
        return _hash(body[0].value.value)
    return None


def _signature_payload(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    args = node.args
    parts = [
        node.name,
        "async" if isinstance(node, ast.AsyncFunctionDef) else "sync",
        _dump(args),
        _dump(node.returns) if node.returns is not None else "",
        "|".join(sorted(_dump(d) for d in node.decorator_list)),
    ]
    return "\x1f".join(parts)


def _params(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    args = node.args
    names = [a.arg for a in args.posonlyargs + args.args + args.kwonlyargs]
    if args.vararg:
        names.append("*" + args.vararg.arg)
    if args.kwarg:
        names.append("**" + args.kwarg.arg)
    return names


def _decorator_parts(expr: ast.expr) -> list[str]:
    if isinstance(expr, ast.Call):
        expr = expr.func
    parts: list[str] = []
    while isinstance(expr, ast.Attribute):
        parts.append(expr.attr)
        expr = expr.value
    if isinstance(expr, ast.Name):
        parts.append(expr.id)
    return list(reversed(parts))


# --------------------------------------------------------------------------
# Fact records. All fields are JSON-serialisable so facts can be cached.
# --------------------------------------------------------------------------


@dataclass
class SymbolFact:
    qualname: str
    name: str
    kind: str  # function | method | class | constant | test
    lineno: int
    end_lineno: int
    parent: str | None
    enclosing_class: str | None
    is_async: bool
    decorators: list[str]
    params: list[str]
    returns: str | None
    hashes: dict[str, str]
    docstring_hash: str | None = None
    bases: list[str] = field(default_factory=list)

    @property
    def is_public(self) -> bool:
        return not self.name.startswith("_")


@dataclass
class ImportFact:
    module: str | None
    level: int
    names: list[list[str | None]]
    lineno: int
    local: bool = False

    @property
    def is_from(self) -> bool:
        return self.names and any(n[0] for n in self.names)


@dataclass
class CallFact:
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
class ReadFact:
    enclosing: str
    enclosing_class: str | None
    parts: list[str]
    lineno: int
    local_names: list[str]
    outer_locals: list[str] = field(default_factory=list)


@dataclass
class DecoratorFact:
    enclosing: str
    enclosing_class: str | None
    parts: list[str]
    lineno: int
    args: list[str]
    keywords: dict[str, Any]


@dataclass
class SqlFact:
    enclosing: str
    statement: str
    lineno: int


@dataclass
class EnvReadFact:
    key: str
    enclosing: str
    lineno: int


@dataclass
class FileFacts:
    path: str
    module: str
    status: str  # ok | parse_error
    content_hash: str
    error: str | None = None
    is_package: bool = False
    is_test_file: bool = False
    symbols: list[SymbolFact] = field(default_factory=list)
    imports: list[ImportFact] = field(default_factory=list)
    calls: list[CallFact] = field(default_factory=list)
    reads: list[ReadFact] = field(default_factory=list)
    decorators: list[DecoratorFact] = field(default_factory=list)
    sql: list[SqlFact] = field(default_factory=list)
    env_reads: list[EnvReadFact] = field(default_factory=list)
    config_declarations: list[list[object]] = field(default_factory=list)
    module_hash: str = ""
    diagnostics: list[str] = field(default_factory=list)
    all_exports: list[str] | None = None
    scope_bindings: dict[str, dict[str, Any]] = field(default_factory=dict)
    class_attributes: dict[str, dict[str, Any]] = field(default_factory=dict)
    router_prefixes: dict[str, str] = field(default_factory=dict)
    event_namespaces: dict[str, str] = field(default_factory=dict)
    language: str = "python"
    exports: list[dict[str, Any]] = field(default_factory=list)
    unresolved: list[dict[str, Any]] = field(default_factory=list)
    type_refs: list[dict[str, Any]] = field(default_factory=list)
    service_metadata: dict[str, str] = field(default_factory=dict)


# --------------------------------------------------------------------------
# Extraction
# --------------------------------------------------------------------------


class _Recorder:
    def __init__(self, facts: FileFacts, module: str, is_test_file: bool) -> None:
        self.facts = facts
        self.module = module
        self.is_test_file = is_test_file

    # ---- symbols ------------------------------------------------------
    def function(self, node: ast.FunctionDef | ast.AsyncFunctionDef, *,
                 parent: str | None, enclosing_class: str | None,
                 outer_locals: list[str] | None = None) -> SymbolFact:
        qualname = f"{parent}.{node.name}" if parent else f"{self.module}.{node.name}"
        kind = "method" if enclosing_class and parent == enclosing_class else "function"
        if self.is_test_file and parent is None and node.name.startswith("test"):
            kind = "test"
        body = _strip_docstring(node.body)
        symbol = SymbolFact(
            qualname=qualname,
            name=node.name,
            kind=kind,
            lineno=node.lineno,
            end_lineno=getattr(node, "end_lineno", node.lineno) or node.lineno,
            parent=parent,
            enclosing_class=enclosing_class,
            is_async=isinstance(node, ast.AsyncFunctionDef),
            decorators=[_dump(d) for d in node.decorator_list],
            params=_params(node),
            returns=_dump(node.returns) if node.returns is not None else None,
            hashes={
                "signature": _hash(_signature_payload(node)),
                "body": _hash(";".join(_dump(stmt) for stmt in body)),
                "decorators": _hash("|".join(_dump(d) for d in node.decorator_list)),
            },
            docstring_hash=_strip_docstring_hash(node.body),
        )
        self.facts.symbols.append(symbol)
        if node.decorator_list:
            self._decorators(node, qualname, enclosing_class)
        self._body(node, qualname, enclosing_class, outer_locals or [])
        if enclosing_class and parent == enclosing_class:
            self._record_class_self_attrs(node, enclosing_class)
            if _is_settings_class(enclosing_class):
                self._config_declarations(node)
        return symbol

    def _config_declarations(self, func: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        """Record ``self.NAME = ...`` inside settings-style classes as config keys."""
        for node in ast.walk(func):
            if not isinstance(node, (ast.Assign, ast.AnnAssign)):
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
                        and target.value.id == "self"):
                    self.facts.config_declarations.append([target.attr, node.lineno])

    def _record_class_self_attrs(self, func: ast.FunctionDef | ast.AsyncFunctionDef,
                                 enclosing_class: str) -> None:
        """Record ``self.attr = ...`` and ``self.attr: T`` inside direct methods."""
        bucket = self.facts.class_attributes.setdefault(
            enclosing_class, {"assignments": {}, "annotations": {}}
        )
        for stmt in func.body:
            self._scan_self_attrs_stmt(stmt, bucket)

    def _scan_self_attrs_stmt(self, node: ast.AST, bucket: dict[str, Any]) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return
        if isinstance(node, ast.Assign):
            rhs_list = _assignment_rhs_facts(node.value)
            for target in node.targets:
                if (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
                        and target.value.id == "self"):
                    bucket["assignments"].setdefault(target.attr, []).extend(rhs_list)
        elif isinstance(node, ast.AnnAssign):
            target = node.target
            if (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
                    and target.value.id == "self"):
                ann = _extract_annotation_name(node.annotation)
                if ann:
                    bucket["annotations"].setdefault(target.attr, ann)
                if node.value is not None:
                    bucket["assignments"].setdefault(target.attr, []).extend(
                        _assignment_rhs_facts(node.value)
                    )
        for child in ast.iter_child_nodes(node):
            self._scan_self_attrs_stmt(child, bucket)

    def klass(self, node: ast.ClassDef, *, parent: str | None) -> SymbolFact:
        qualname = f"{parent}.{node.name}" if parent else f"{self.module}.{node.name}"
        body = _strip_docstring(node.body)
        non_def = [stmt for stmt in body
                   if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        symbol = SymbolFact(
            qualname=qualname,
            name=node.name,
            kind="class",
            lineno=node.lineno,
            end_lineno=getattr(node, "end_lineno", node.lineno) or node.lineno,
            parent=parent,
            enclosing_class=None,
            is_async=False,
            decorators=[_dump(d) for d in node.decorator_list],
            params=[],
            returns=None,
            hashes={
                "signature": _hash(node.name + "|" + "|".join(_dump(b) for b in node.bases)),
                "body": _hash(";".join(_dump(stmt) for stmt in non_def)),
                "bases": _hash("|".join(_dump(b) for b in node.bases)),
                "decorators": _hash("|".join(_dump(d) for d in node.decorator_list)),
            },
            docstring_hash=_strip_docstring_hash(node.body),
            bases=[_text(b) for b in node.bases],
        )
        self.facts.symbols.append(symbol)
        attr_bucket = self.facts.class_attributes.setdefault(
            qualname, {"assignments": {}, "annotations": {}}
        )
        is_settings = _is_settings_class(qualname)
        class_visitor = _CallVisitor(self.facts, qualname, qualname, [], [], recorder=self)
        for decorator in node.decorator_list:
            class_visitor.visit(decorator)
        for base in node.bases:
            class_visitor.visit(base)
        for stmt in body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.function(stmt, parent=qualname, enclosing_class=qualname)
            elif isinstance(stmt, ast.ClassDef):
                self.klass(stmt, parent=qualname)
            elif isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                self.constant(stmt, parent=qualname)
                self._record_class_body_attr(stmt, attr_bucket, is_settings)
                class_visitor.visit(stmt)
            else:
                class_visitor.visit(stmt)
        return symbol

    def _record_class_body_attr(self, node: ast.Assign | ast.AnnAssign,
                                bucket: dict[str, Any], is_settings: bool) -> None:
        if isinstance(node, ast.Assign):
            rhs_list = _assignment_rhs_facts(node.value)
            for target in node.targets:
                if isinstance(target, ast.Name):
                    bucket["assignments"].setdefault(target.id, []).extend(rhs_list)
                    if is_settings:
                        self.facts.config_declarations.append([target.id, node.lineno])
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            name = node.target.id
            ann = _extract_annotation_name(node.annotation)
            if ann:
                bucket["annotations"].setdefault(name, ann)
            if node.value is not None:
                bucket["assignments"].setdefault(name, []).extend(_assignment_rhs_facts(node.value))
            if is_settings:
                self.facts.config_declarations.append([name, node.lineno])

    def constant(self, node: ast.Assign | ast.AnnAssign, *, parent: str | None) -> None:
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        value = node.value
        if value is None:
            return
        for target in targets:
            if not isinstance(target, ast.Name):
                continue
            qualname = f"{parent}.{target.id}" if parent else f"{self.module}.{target.id}"
            self.facts.symbols.append(
                SymbolFact(
                    qualname=qualname,
                    name=target.id,
                    kind="constant",
                    lineno=node.lineno,
                    end_lineno=getattr(node, "end_lineno", node.lineno) or node.lineno,
                    parent=parent,
                    enclosing_class=None,
                    is_async=False,
                    decorators=[],
                    params=[],
                    returns=None,
                    hashes={
                        "value": _hash(_dump(value)),
                        "annotation": _hash(_dump(node.annotation)) if getattr(node, "annotation", None) else "",
                    },
                )
            )

    # ---- bodies -------------------------------------------------------
    def _body(self, func: ast.FunctionDef | ast.AsyncFunctionDef, qualname: str,
              enclosing_class: str | None, outer_locals: list[str]) -> None:
        local_names, scope_info = _collect_scope_details(func)
        self.facts.scope_bindings[qualname] = scope_info
        globals_set = set(scope_info.get("globals", ()))
        filtered_outer = sorted(set(outer_locals) - globals_set)
        visitor = _CallVisitor(
            self.facts, qualname, enclosing_class, local_names, filtered_outer, recorder=self
        )
        for decorator in func.decorator_list:
            dparts = _decorator_parts(decorator)
            if dparts and dparts[-1] in (ROUTE_METHODS | SUBSCRIBE_NAMES):
                continue
            visitor.visit(decorator)
        for default in list(func.args.defaults) + [d for d in func.args.kw_defaults if d]:
            visitor.visit(default)
        for stmt in func.body:
            visitor.visit(stmt)

    def _decorators(self, func: ast.FunctionDef | ast.AsyncFunctionDef, qualname: str,
                    enclosing_class: str | None) -> None:
        for decorator in func.decorator_list:
            call = decorator if isinstance(decorator, ast.Call) else None
            parts = _decorator_parts(decorator)
            if not parts:
                continue
            args: list[str] = []
            keywords: dict[str, Any] = {}
            if call is not None:
                args = [a.value for a in call.args
                        if isinstance(a, ast.Constant) and isinstance(a.value, str)]
                for kw in call.keywords:
                    if kw.arg is None:
                        continue
                    if isinstance(kw.value, ast.Constant):
                        keywords[kw.arg] = kw.value.value
                    elif isinstance(kw.value, (ast.List, ast.Tuple)):
                        values = [e.value for e in kw.value.elts
                                  if isinstance(e, ast.Constant) and isinstance(e.value, str)]
                        if values:
                            keywords[kw.arg] = values
            self.facts.decorators.append(
                DecoratorFact(
                    enclosing=qualname,
                    enclosing_class=enclosing_class,
                    parts=parts,
                    lineno=decorator.lineno,
                    args=args,
                    keywords=keywords,
                )
            )


class _CallVisitor(ast.NodeVisitor):
    """Collect calls and top-level reads while respecting nested/comprehension scopes."""

    def __init__(self, facts: FileFacts, enclosing: str, enclosing_class: str | None,
                 local_names: list[str], outer_locals: list[str] | None = None,
                 recorder: _Recorder | None = None) -> None:
        self.facts = facts
        self.enclosing = enclosing
        self.enclosing_class = enclosing_class
        self.local_names = list(local_names)
        self.outer_locals = list(outer_locals or [])
        self.recorder = recorder

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        if self.recorder is not None:
            combined_outer = sorted(set(self.local_names) | set(self.outer_locals))
            self.recorder.function(
                node,
                parent=self.enclosing,
                enclosing_class=self.enclosing_class,
                outer_locals=combined_outer,
            )
            return
        for decorator in node.decorator_list:
            self.visit(decorator)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        if self.recorder is not None:
            self.recorder.klass(node, parent=self.enclosing)
            return
        for base in node.bases:
            self.visit(base)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        lambda_params = [a.arg for a in node.args.posonlyargs + node.args.args + node.args.kwonlyargs]
        if node.args.vararg:
            lambda_params.append(node.args.vararg.arg)
        if node.args.kwarg:
            lambda_params.append(node.args.kwarg.arg)
        saved = list(self.local_names)
        self.local_names = sorted(set(self.local_names) | set(lambda_params))
        try:
            for default in list(node.args.defaults) + [d for d in node.args.kw_defaults if d]:
                self.visit(default)
            self.visit(node.body)
        finally:
            self.local_names = saved

    def _visit_comprehension(self, node: ast.AST, inner_exprs: list[ast.expr]) -> None:
        generators = getattr(node, "generators", ())
        saved = list(self.local_names)
        comp_names: set[str] = set()
        try:
            for gen in generators:
                self.visit(gen.iter)
                comp_names.update(_target_names(gen.target))
                self.local_names = sorted(set(saved) | comp_names)
                for cond in gen.ifs:
                    self.visit(cond)
            self.local_names = sorted(set(saved) | comp_names)
            for expr in inner_exprs:
                self.visit(expr)
        finally:
            self.local_names = saved

    def visit_ListComp(self, node: ast.ListComp) -> None:
        self._visit_comprehension(node, [node.elt])

    def visit_SetComp(self, node: ast.SetComp) -> None:
        self._visit_comprehension(node, [node.elt])

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
        self._visit_comprehension(node, [node.elt])

    def visit_DictComp(self, node: ast.DictComp) -> None:
        self._visit_comprehension(node, [node.key, node.value])

    def visit_Call(self, node: ast.Call) -> None:
        parts = _expr_parts(node.func)
        strings = [a.value for a in node.args
                   if isinstance(a, ast.Constant) and isinstance(a.value, str)]
        kw_strings = {
            kw.arg: kw.value.value
            for kw in node.keywords
            if kw.arg and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str)
        }
        if parts:
            self.facts.calls.append(
                CallFact(
                    enclosing=self.enclosing,
                    enclosing_class=self.enclosing_class,
                    parts=parts,
                    lineno=node.lineno,
                    local_names=list(self.local_names),
                    positional_strings=strings,
                    n_args=len(node.args),
                    keywords=[kw.arg for kw in node.keywords if kw.arg],
                    outer_locals=list(self.outer_locals),
                    kw_strings=kw_strings,
                )
            )
            self._maybe_sql(parts, node, strings)
            self._maybe_env(parts, node, strings)
        else:
            chained = _extract_chained_call(node.func)
            if chained is not None:
                base_parts, tail_attrs = chained
                self.facts.calls.append(
                    CallFact(
                        enclosing=self.enclosing,
                        enclosing_class=self.enclosing_class,
                        parts=tail_attrs,
                        lineno=node.lineno,
                        local_names=list(self.local_names),
                        positional_strings=strings,
                        n_args=len(node.args),
                        keywords=[kw.arg for kw in node.keywords if kw.arg],
                        outer_locals=list(self.outer_locals),
                        receiver_call=base_parts,
                        kw_strings=kw_strings,
                    )
                )
            elif isinstance(node.func, ast.IfExp):
                cand_rhs = _assignment_rhs_facts(node.func)
                if cand_rhs:
                    self.facts.calls.append(
                        CallFact(
                            enclosing=self.enclosing,
                            enclosing_class=self.enclosing_class,
                            parts=["<ifexp>"],
                            lineno=node.lineno,
                            local_names=list(self.local_names),
                            positional_strings=strings,
                            n_args=len(node.args),
                            keywords=[kw.arg for kw in node.keywords if kw.arg],
                            outer_locals=list(self.outer_locals),
                            conditional_targets=cand_rhs,
                            kw_strings=kw_strings,
                        )
                    )
        # Visit arguments and inner calls (for chained constructors / conditional callees).
        if isinstance(node.func, (ast.Call, ast.IfExp)):
            self.visit(node.func)
        elif isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Call):
            if not (parts and parts[0] in ("__super__", "__super_explicit__")):
                self.visit(node.func.value)
        for arg in node.args:
            self.visit(arg)
        for kw in node.keywords:
            self.visit(kw.value)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        chain = _expr_parts(node.value)
        if chain and chain[-1] == "environ":
            value = node.slice
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                self.facts.env_reads.append(
                    EnvReadFact(key=value.value, enclosing=self.enclosing, lineno=node.lineno)
                )
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        parts = _expr_parts(node)
        if parts:
            self.facts.reads.append(
                ReadFact(
                    enclosing=self.enclosing,
                    enclosing_class=self.enclosing_class,
                    parts=parts,
                    lineno=node.lineno,
                    local_names=list(self.local_names),
                    outer_locals=list(self.outer_locals),
                )
            )
        # Do not descend into ``value``: the full chain is recorded once.

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, ast.Load):
            self.facts.reads.append(
                ReadFact(
                    enclosing=self.enclosing,
                    enclosing_class=self.enclosing_class,
                    parts=[node.id],
                    lineno=node.lineno,
                    local_names=list(self.local_names),
                    outer_locals=list(self.outer_locals),
                )
            )

    # ---- detectors ----------------------------------------------------
    def _maybe_sql(self, parts: list[str], node: ast.Call, strings: list[str]) -> None:
        if not parts or parts[-1] not in EXECUTE_CALL_NAMES:
            return
        for text in strings:
            head = text.lstrip()[:12].upper()
            if any(head.startswith(kw) for kw in ("SELECT", "INSERT", "UPDATE", "DELETE",
                                                  "WITH ", "CREATE", "ALTER", "DROP", "REPLACE")):
                self.facts.sql.append(
                    SqlFact(enclosing=self.enclosing, statement=text, lineno=node.lineno)
                )
                return
        # No SQL string literal: the statement is dynamic. Recorded (empty
        # statement) so the resolver reports it as unresolved rather than safe.
        self.facts.sql.append(SqlFact(enclosing=self.enclosing, statement="", lineno=node.lineno))

    def _maybe_env(self, parts: list[str], node: ast.Call, strings: list[str]) -> None:
        if not strings:
            return
        if len(parts) >= 2 and parts[-2] == "environ" and parts[-1] in ENV_ACCESSORS:
            self.facts.env_reads.append(
                EnvReadFact(key=strings[0], enclosing=self.enclosing, lineno=node.lineno)
            )
        elif parts[-1] in ENV_ACCESSORS and parts[0] == "os":
            self.facts.env_reads.append(
                EnvReadFact(key=strings[0], enclosing=self.enclosing, lineno=node.lineno)
            )


def _expr_parts(expr: ast.expr) -> list[str]:
    parts: list[str] = []
    current: ast.expr = expr
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if isinstance(current, ast.Call):
        func_parts = _expr_parts(current.func)
        if func_parts == ["super"]:
            if not current.args:
                return ["__super__", *reversed(parts)]
            first = _expr_parts(current.args[0])
            if first:
                return ["__super_explicit__", ".".join(first), *reversed(parts)]
        return []  # chained call result: not a resolvable name
    if isinstance(current, ast.Name):
        parts.append(current.id)
        return list(reversed(parts))
    return []


def _target_names(target: ast.AST) -> set[str]:
    if isinstance(target, ast.Name):
        return {target.id}
    if isinstance(target, (ast.Tuple, ast.List)):
        names: set[str] = set()
        for elt in target.elts:
            names.update(_target_names(elt))
        return names
    if isinstance(target, ast.Starred):
        return _target_names(target.value)
    return set()


def _extract_annotation_name(expr: ast.expr | None) -> str | None:
    if expr is None:
        return None
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        try:
            parsed = ast.parse(expr.value, mode="eval").body
        except SyntaxError:
            return None
        return _extract_annotation_name(parsed)
    parts = _expr_parts(expr)
    if parts:
        return ".".join(parts)
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.BitOr):
        left = _extract_annotation_name(expr.left)
        right = _extract_annotation_name(expr.right)
        if _is_none_type(expr.left) and right:
            return right
        if _is_none_type(expr.right) and left:
            return left
        return None
    if isinstance(expr, ast.Subscript):
        base = _expr_parts(expr.value)
        if base and base[-1] == "Optional":
            return _extract_annotation_name(expr.slice)
        if base and base[-1] == "Union" and isinstance(expr.slice, ast.Tuple):
            non_none = [e for e in expr.slice.elts if not _is_none_type(e)]
            if len(non_none) == 1:
                return _extract_annotation_name(non_none[0])
            return None
        if base:
            return ".".join(base)
    return None


def _is_none_type(expr: ast.expr) -> bool:
    return (isinstance(expr, ast.Constant) and expr.value is None) or (
        isinstance(expr, ast.Name) and expr.id == "None"
    )


def _extract_chained_call(expr: ast.expr) -> tuple[list[str], list[str]] | None:
    """Extract ``(base_call_parts, tail_attrs)`` for ``Runner().execute()`` shapes."""
    tail: list[str] = []
    cur: ast.expr = expr
    while isinstance(cur, ast.Attribute):
        tail.append(cur.attr)
        cur = cur.value
    if not tail or not isinstance(cur, ast.Call):
        return None
    base_parts = _expr_parts(cur.func)
    if not base_parts or base_parts[0] in ("__super__", "__super_explicit__"):
        return None
    return base_parts, list(reversed(tail))


def _eval_static_condition(test: ast.expr) -> tuple[bool, bool]:
    """Return ``(decidable, value)`` when ``test`` is statically constant."""
    if isinstance(test, ast.Constant):
        return True, bool(test.value)
    if isinstance(test, ast.Name) and test.id in ("True", "False", "None"):
        return True, (test.id == "True")
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        ok, val = _eval_static_condition(test.operand)
        if ok:
            return True, not val
    return False, False


def _assignment_rhs_facts(expr: ast.expr | None) -> list[dict[str, Any]]:
    if expr is None:
        return [{"kind": "unknown"}]
    if isinstance(expr, ast.IfExp):
        decidable, val = _eval_static_condition(expr.test)
        if decidable:
            return _assignment_rhs_facts(expr.body if val else expr.orelse)
        return _assignment_rhs_facts(expr.body) + _assignment_rhs_facts(expr.orelse)
    if isinstance(expr, ast.Call):
        parts = _expr_parts(expr.func)
        if parts and parts[0] not in ("__super__", "__super_explicit__"):
            return [{"kind": "call", "parts": parts}]
        return [{"kind": "unknown"}]
    parts = _expr_parts(expr)
    if parts and parts[0] not in ("__super__", "__super_explicit__"):
        return [{"kind": "name", "parts": parts}]
    return [{"kind": "unknown"}]


def _assignment_rhs_fact(expr: ast.expr | None) -> dict[str, Any]:
    return _assignment_rhs_facts(expr)[0]


def _collect_scope_details(func: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[list[str], dict[str, Any]]:
    """Collect lexical bindings, annotations, and assignments for one function scope."""
    names: set[str] = set()
    params: list[str] = []
    annotations: dict[str, str] = {}
    assignments: dict[str, list[dict[str, Any]]] = {}
    globals_list: set[str] = set()
    nonlocals_list: set[str] = set()

    args = func.args
    all_args = args.posonlyargs + args.args + args.kwonlyargs
    for a in all_args:
        names.add(a.arg)
        params.append(a.arg)
        ann = _extract_annotation_name(a.annotation)
        if ann:
            annotations[a.arg] = ann
        if a.arg not in ("self", "cls"):
            assignments.setdefault(a.arg, []).append({"kind": "unknown"})
    if args.vararg:
        names.add(args.vararg.arg)
        params.append(args.vararg.arg)
        assignments.setdefault(args.vararg.arg, []).append({"kind": "unknown"})
    if args.kwarg:
        names.add(args.kwarg.arg)
        params.append(args.kwarg.arg)
        assignments.setdefault(args.kwarg.arg, []).append({"kind": "unknown"})

    def record_unknown(name: str) -> None:
        names.add(name)
        assignments.setdefault(name, []).append({"kind": "unknown"})

    def visit(node: ast.AST) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
            return
        if isinstance(node, ast.ClassDef):
            names.add(node.name)
            return
        if isinstance(node, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            return
        if isinstance(node, ast.Assign):
            rhs_list = _assignment_rhs_facts(node.value)
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
                    assignments.setdefault(target.id, []).extend(rhs_list)
                else:
                    for name in _target_names(target):
                        record_unknown(name)
            return
        if isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name):
                tname = node.target.id
                names.add(tname)
                ann = _extract_annotation_name(node.annotation)
                if ann:
                    annotations[tname] = ann
                if node.value is not None:
                    assignments.setdefault(tname, []).extend(_assignment_rhs_facts(node.value))
            return
        if isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name):
            record_unknown(node.target.id)
            return
        if isinstance(node, (ast.For, ast.AsyncFor)):
            for name in _target_names(node.target):
                record_unknown(name)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if item.optional_vars is not None:
                    for name in _target_names(item.optional_vars):
                        record_unknown(name)
        elif isinstance(node, ast.NamedExpr):
            record_unknown(node.target.id)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names.add(node.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                bname = (alias.asname or alias.name).split(".")[0]
                record_unknown(bname)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            record_unknown(node.name)
        elif isinstance(node, ast.Global):
            for name in node.names:
                globals_list.add(name)
                names.discard(name)
            return
        elif isinstance(node, ast.Nonlocal):
            for name in node.names:
                nonlocals_list.add(name)
                names.add(name)
            return
        for child in ast.iter_child_nodes(node):
            visit(child)

    for stmt in func.body:
        visit(stmt)
    for gname in globals_list:
        names.discard(gname)
        assignments.pop(gname, None)
    return sorted(names), {
        "params": params,
        "annotations": annotations,
        "assignments": assignments,
        "globals": sorted(globals_list),
        "nonlocals": sorted(nonlocals_list),
    }


def _collect_locals(func: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    names, _ = _collect_scope_details(func)
    return names

def module_name_for(rel_path: str, init_dirs: set[str]) -> tuple[str, bool]:
    """Derive the module qualname for a file, honouring ``__init__.py`` roots."""
    parts = rel_path[:-3].split("/")
    is_package = parts[-1] == "__init__"
    dirs = parts[:-1]
    if not dirs:
        return (parts[-1], is_package) if not is_package else ("", True)
    count = 0
    for _ in reversed(dirs):
        candidate = "/".join(dirs[: len(dirs) - count])
        if candidate in init_dirs:
            count += 1
        else:
            break
    if count == 0:
        base = dirs
    else:
        base = dirs[len(dirs) - count:]
    name_parts = base + ([] if is_package else [parts[-1]])
    return ".".join(name_parts), is_package


CONFIG_CLASS_SUFFIXES = ("Settings", "Config", "Configuration", "Options")
CONFIG_MODULE_STEMS = ("config", "settings", "configuration", "conf", "options")


def _is_settings_class(qualname: str) -> bool:
    parts = qualname.split(".")
    if not parts:
        return False
    cls = parts[-1]
    if any(cls.endswith(suffix) for suffix in CONFIG_CLASS_SUFFIXES):
        return True
    return len(parts) >= 2 and parts[-2].lower() in CONFIG_MODULE_STEMS


def is_test_path(rel_path: str) -> bool:
    lowered = rel_path.lower()
    segments = lowered.split("/")
    name = segments[-1]
    if name.startswith("test_") or name.endswith("_test.py"):
        return True
    return "tests" in segments[:-1] or "test" in segments[:-1]


def extract_python(rel_path: str, module: str, text: str, content_hash: str,
                   *, is_package: bool = False) -> FileFacts:
    is_test_file = is_test_path(rel_path)
    facts = FileFacts(
        path=rel_path,
        module=module,
        status="ok",
        content_hash=content_hash,
        is_package=is_package,
        is_test_file=is_test_file,
    )
    try:
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            tree = ast.parse(text, filename=rel_path)
    except SyntaxError as exc:
        facts.status = "parse_error"
        facts.error = f"{exc.__class__.__name__}: {exc.msg} at line {exc.lineno}"
        facts.diagnostics.append(f"parse error: {facts.error}")
        return facts
    except (ValueError, RecursionError, MemoryError) as exc:  # hostile input must not crash
        facts.status = "parse_error"
        facts.error = f"{exc.__class__.__name__} while parsing"
        facts.diagnostics.append(f"parse error: {facts.error}")
        return facts

    recorder = _Recorder(facts, module, is_test_file)
    facts.module_hash = _hash(";".join(_dump(stmt) for stmt in tree.body))
    _walk_scope(tree.body, recorder, parent=None, enclosing_class=None)
    return facts


def _extract_all_exports(stmt: ast.Assign | ast.AnnAssign) -> list[str] | None:
    targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
    if not any(isinstance(t, ast.Name) and t.id == "__all__" for t in targets):
        return None
    val = stmt.value
    if not isinstance(val, (ast.List, ast.Tuple)):
        return None
    if not all(isinstance(elt, ast.Constant) and isinstance(elt.value, str) for elt in val.elts):
        return None
    return [elt.value for elt in val.elts if isinstance(elt, ast.Constant) and isinstance(elt.value, str)]


def _extract_router_prefix(stmt: ast.Assign | ast.AnnAssign) -> tuple[str, str] | None:
    targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
    if len(targets) != 1 or not isinstance(targets[0], ast.Name):
        return None
    val = stmt.value
    if not isinstance(val, ast.Call):
        return None
    func_parts = _expr_parts(val.func)
    if not func_parts:
        return None
    if func_parts[-1] not in ("APIRouter", "Blueprint"):
        return None
    for kw in val.keywords:
        if kw.arg in ("prefix", "url_prefix") and isinstance(kw.value, ast.Constant) \
                and isinstance(kw.value.value, str):
            return targets[0].id, kw.value.value
    return None


def _extract_event_namespace(stmt: ast.Assign | ast.AnnAssign) -> tuple[str, str] | None:
    targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
    if len(targets) != 1 or not isinstance(targets[0], ast.Name):
        return None
    val = stmt.value
    if not isinstance(val, ast.Call):
        return None
    func_parts = _expr_parts(val.func)
    if not func_parts or func_parts[-1] not in ("EventBus", "Bus", "EventEmitter"):
        return None
    for kw in val.keywords:
        if kw.arg in ("namespace", "env", "service") and isinstance(kw.value, ast.Constant) \
                and isinstance(kw.value.value, str) and kw.value.value.strip():
            return targets[0].id, kw.value.value.strip()
    return None


def _walk_scope(body: list[ast.stmt], recorder: _Recorder, *, parent: str | None,
                enclosing_class: str | None) -> None:
    """Walk module/if/try/with bodies, recording symbols and module-level code."""
    local_names = _module_locals(body)
    mod_bucket = recorder.facts.scope_bindings.setdefault(
        recorder.module, {"params": [], "annotations": {}, "assignments": {}, "globals": [], "nonlocals": []}
    )
    for stmt in body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            recorder.function(stmt, parent=parent, enclosing_class=enclosing_class)
        elif isinstance(stmt, ast.ClassDef):
            recorder.klass(stmt, parent=parent)
        elif isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            recorder.constant(stmt, parent=parent)
            if parent is None and enclosing_class is None:
                exports = _extract_all_exports(stmt)
                if exports is not None:
                    recorder.facts.all_exports = exports
                router_pref = _extract_router_prefix(stmt)
                if router_pref is not None:
                    recorder.facts.router_prefixes[router_pref[0]] = router_pref[1]
                event_ns = _extract_event_namespace(stmt)
                if event_ns is not None:
                    recorder.facts.event_namespaces[event_ns[0]] = event_ns[1]
                targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
                rhs_list = _assignment_rhs_facts(stmt.value)
                for target in targets:
                    if isinstance(target, ast.Name):
                        mod_bucket["assignments"].setdefault(target.id, []).extend(rhs_list)
                        if isinstance(stmt, ast.AnnAssign):
                            ann = _extract_annotation_name(stmt.annotation)
                            if ann:
                                mod_bucket["annotations"][target.id] = ann
            visitor = _CallVisitor(recorder.facts, recorder.module, None, local_names, recorder=recorder)
            visitor.visit(stmt)
        elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
            recorder.facts.imports.append(_import_fact(stmt))
        elif isinstance(stmt, (ast.If, ast.Try, ast.With, ast.For, ast.While)):
            blocks = [getattr(stmt, "body", []), getattr(stmt, "orelse", [])]
            blocks.extend(handler.body for handler in getattr(stmt, "handlers", []))
            blocks.append(getattr(stmt, "finalbody", []))
            for block in blocks:
                if block:
                    _walk_scope(block, recorder, parent=parent, enclosing_class=enclosing_class)
        else:
            visitor = _CallVisitor(recorder.facts, recorder.module, None, local_names, recorder=recorder)
            visitor.visit(stmt)


def _module_locals(body: list[ast.stmt]) -> list[str]:
    names: set[str] = set()

    def visit(node: ast.AST) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
            return
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                names.add((alias.asname or alias.name).split(".")[0])
        for child in ast.iter_child_nodes(node):
            visit(child)

    for stmt in body:
        visit(stmt)
    return sorted(names)


def _import_fact(node: ast.Import | ast.ImportFrom) -> ImportFact:
    if isinstance(node, ast.Import):
        return ImportFact(
            module=None,
            level=0,
            names=[[alias.name, alias.asname] for alias in node.names],
            lineno=node.lineno,
        )
    return ImportFact(
        module=node.module,
        level=node.level or 0,
        names=[[alias.name, alias.asname] for alias in node.names],
        lineno=node.lineno,
    )


def iter_symbols(facts: FileFacts) -> Iterator[SymbolFact]:
    return iter(facts.symbols)
