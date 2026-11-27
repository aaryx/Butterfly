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
PUBLISH_ROOTS = frozenset({"bus", "event_bus", "producer", "events", "dispatcher", "publisher"})
SUBSCRIBE_ROOTS = frozenset({"bus", "event_bus", "consumer", "events", "subscriber"})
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


@dataclass
class ReadFact:
    enclosing: str
    enclosing_class: str | None
    parts: list[str]
    lineno: int
    local_names: list[str]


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
                 parent: str | None, enclosing_class: str | None) -> SymbolFact:
        qualname = f"{parent}.{node.name}" if parent else f"{self.module}.{node.name}"
        kind = "method" if enclosing_class else "function"
        if self.is_test_file and node.name.startswith("test"):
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
        self._body(node, qualname, enclosing_class)
        if enclosing_class and _is_settings_class(enclosing_class):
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
        for stmt in body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.function(stmt, parent=qualname, enclosing_class=qualname)
            elif isinstance(stmt, ast.ClassDef):
                self.klass(stmt, parent=qualname)
            elif isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                self.constant(stmt, parent=qualname)
        return symbol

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
              enclosing_class: str | None) -> None:
        local_names = _collect_locals(func)
        visitor = _CallVisitor(self.facts, qualname, enclosing_class, local_names)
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
    """Collect calls and top-level reads without descending into nested scopes."""

    def __init__(self, facts: FileFacts, enclosing: str, enclosing_class: str | None,
                 local_names: list[str]) -> None:
        self.facts = facts
        self.enclosing = enclosing
        self.enclosing_class = enclosing_class
        self.local_names = local_names

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:  # nested: skipped
        for decorator in node.decorator_list:
            self.visit(decorator)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for base in node.bases:
            self.visit(base)

    def visit_Call(self, node: ast.Call) -> None:
        parts = _expr_parts(node.func)
        if parts:
            strings = [a.value for a in node.args
                       if isinstance(a, ast.Constant) and isinstance(a.value, str)]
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
                )
            )
            self._maybe_sql(parts, node, strings)
            self._maybe_env(parts, node, strings)
        # Visit arguments but not the callee expression (already recorded).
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
        return []  # chained call result: not a resolvable name
    if isinstance(current, ast.Name):
        parts.append(current.id)
        return list(reversed(parts))
    return []


def _collect_locals(func: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    """Names bound in a function scope, flow-insensitively.

    Documented limitation: a binding anywhere in the function shadows the module
    name for the whole body, which is conservative (it yields "unresolved"
    rather than a wrongly confirmed edge).
    """
    names: set[str] = set()
    args = func.args
    for a in args.posonlyargs + args.args + args.kwonlyargs:
        names.add(a.arg)
    if args.vararg:
        names.add(args.vararg.arg)
    if args.kwarg:
        names.add(args.kwarg.arg)

    def visit(node: ast.AST) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
            for decorator in node.decorator_list:
                visit(decorator)
            for default in list(node.args.defaults) + [d for d in node.args.kw_defaults if d]:
                visit(default)
            return
        if isinstance(node, ast.ClassDef):
            names.add(node.name)
            return
        if isinstance(node, ast.Lambda):
            for a in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
                names.add(a.arg)
            visit(node.body)
            return
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names.add(node.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                names.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(node, ast.ExceptHandler) and node.name:
            names.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            for name in node.names:
                names.discard(name)
        for child in ast.iter_child_nodes(node):
            visit(child)

    for stmt in func.body:
        visit(stmt)
    return sorted(names)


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


def _walk_scope(body: list[ast.stmt], recorder: _Recorder, *, parent: str | None,
                enclosing_class: str | None) -> None:
    """Walk module/if/try/with bodies, recording symbols and module-level code."""
    local_names = _module_locals(body)
    for stmt in body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            recorder.function(stmt, parent=parent, enclosing_class=enclosing_class)
        elif isinstance(stmt, ast.ClassDef):
            recorder.klass(stmt, parent=parent)
        elif isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            recorder.constant(stmt, parent=parent)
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
            visitor = _CallVisitor(recorder.facts, recorder.module, None, local_names)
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
