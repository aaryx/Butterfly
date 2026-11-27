"""Cross-layer contract parsers: SQL, OpenAPI, configuration, workflows.

These are pure functions over text. They never execute SQL, never connect to a
database and never read secret values into reports.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

# ---------------------------------------------------------------------------
# SQL
# ---------------------------------------------------------------------------

_IDENT = r"[A-Za-z_][A-Za-z0-9_$]*"
_QUALIFIED = r'(?:"?[A-Za-z_][A-Za-z0-9_$]*"?\.)?"?[A-Za-z_][A-Za-z0-9_$]*"?'


@dataclass
class SqlStatement:
    kind: str  # select | insert | update | delete | create_table | alter_table | drop_table
    reads: list[str] = field(default_factory=list)
    writes: list[str] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)  # "table.column"
    create_columns: list[tuple[str, str, bool]] = field(default_factory=list)
    raw_head: str = ""


def _clean(identifier: str) -> str:
    return identifier.replace('"', "").strip()


def _split_table(identifier: str) -> str:
    return _clean(identifier.split(".")[-1]).lower()


_DDL_RE = re.compile(r"^\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(" + _QUALIFIED + r")\s*\(",
                     re.IGNORECASE | re.DOTALL)
_ALTER_ADD = re.compile(r"^\s*ALTER\s+TABLE\s+(" + _QUALIFIED + r")\s+ADD\s+(?:COLUMN\s+)?(" + _IDENT + r")",
                        re.IGNORECASE)
_ALTER_DROP = re.compile(r"^\s*ALTER\s+TABLE\s+(" + _QUALIFIED + r")\s+DROP\s+(?:COLUMN\s+)?(" + _IDENT + r")",
                         re.IGNORECASE)
_DROP_TABLE = re.compile(r"^\s*DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?(" + _QUALIFIED + r")", re.IGNORECASE)
_INSERT = re.compile(r"^\s*(?:INSERT|REPLACE)\s+INTO\s+(" + _QUALIFIED + r")\s*(?:\(([^)]*)\))?",
                     re.IGNORECASE | re.DOTALL)
_UPDATE = re.compile(r"^\s*UPDATE\s+(" + _QUALIFIED + r")\s+SET\s+(.*?)(?:\bWHERE\b|$)",
                     re.IGNORECASE | re.DOTALL)
_DELETE = re.compile(r"^\s*DELETE\s+FROM\s+(" + _QUALIFIED + r")", re.IGNORECASE)
_SELECT = re.compile(r"^\s*(?:WITH\s+.*?\bAS\s*\(.*?\)\s*)?SELECT\s+", re.IGNORECASE | re.DOTALL)
_FROM = re.compile(r"\bFROM\s+(" + _QUALIFIED + r")", re.IGNORECASE)
_JOIN = re.compile(r"\bJOIN\s+(" + _QUALIFIED + r")", re.IGNORECASE)
_INTO = re.compile(r"\bINTO\s+(" + _QUALIFIED + r")", re.IGNORECASE)


def _table_columns(schema: dict[str, set[str]] | None, table: str) -> set[str]:
    if not schema:
        return set()
    return schema.get(table.lower(), set())


def parse_sql(statement: str, schema: dict[str, set[str]] | None = None) -> SqlStatement | None:
    """Classify one SQL statement. Unsupported shapes return ``None``.

    Column extraction is conservative: columns are only reported when they are
    syntactically explicit (INSERT column lists, UPDATE SET targets, qualified
    ``t.c`` references) or when the statement touches exactly one table whose
    schema is known and the identifier matches a known column.
    """
    text = statement.strip().rstrip(";")
    if not text:
        return None
    schema = schema or {}
    ddl = _DDL_RE.match(text)
    if ddl:
        table = _split_table(ddl.group(1))
        body = _balanced_body(text, ddl.end() - 1)
        columns: list[tuple[str, str, bool]] = []
        for raw in _split_top_level(body):
            piece = raw.strip().rstrip(",")
            if not piece:
                continue
            upper = piece.upper()
            if upper.startswith(("PRIMARY ", "FOREIGN ", "UNIQUE", "CONSTRAINT", "CHECK", "KEY ")):
                continue
            match = re.match(r'^"?(' + _IDENT + r')"?\s+([^,]+)$', piece, re.DOTALL)
            if not match:
                continue
            name = match.group(1)
            decl = match.group(2)
            nullable = "NOT NULL" not in decl.upper()
            columns.append((table, name.lower(), nullable))
        return SqlStatement(
            kind="create_table",
            writes=[table],
            create_columns=columns,
            columns=[f"{table}.{col}" for _t, col, _n in columns],
            raw_head=text[:80],
        )

    alter_add = _ALTER_ADD.match(text)
    if alter_add:
        table = _split_table(alter_add.group(1))
        column = alter_add.group(2).lower()
        return SqlStatement(kind="alter_table", writes=[table], columns=[f"{table}.{column}"],
                            raw_head=text[:80])
    alter_drop = _ALTER_DROP.match(text)
    if alter_drop:
        table = _split_table(alter_drop.group(1))
        column = alter_drop.group(2).lower()
        return SqlStatement(kind="alter_table", writes=[table], columns=[f"{table}.{column}"],
                            raw_head=text[:80])
    drop = _DROP_TABLE.match(text)
    if drop:
        table = _split_table(drop.group(1))
        return SqlStatement(kind="drop_table", writes=[table], raw_head=text[:80])

    insert = _INSERT.match(text)
    if insert:
        table = _split_table(insert.group(1))
        columns = []
        if insert.group(2):
            columns = sorted({f"{table}.{_clean(c).lower()}" for c in insert.group(2).split(",")
                              if _clean(c)})
        return SqlStatement(kind="insert", writes=[table], columns=columns, raw_head=text[:80])

    update = _UPDATE.match(text)
    if update:
        table = _split_table(update.group(1))
        columns = []
        for assignment in _split_top_level(update.group(2)):
            target = assignment.split("=")[0].strip()
            if re.match(r"^" + _QUALIFIED + r"$", target):
                columns.append(f"{table}.{_clean(target.split('.')[-1]).lower()}")
        clauses = text[update.start(2):]
        columns.extend(_column_refs(clauses, {table}, schema))
        return SqlStatement(kind="update", writes=[table], reads=[table],
                            columns=sorted(set(columns)), raw_head=text[:80])

    delete = _DELETE.match(text)
    if delete:
        table = _split_table(delete.group(1))
        columns = _column_refs(text, {table}, schema)
        return SqlStatement(kind="delete", writes=[table], reads=[table], columns=columns,
                            raw_head=text[:80])

    if _SELECT.match(text):
        tables: list[str] = []
        for pattern in (_FROM, _JOIN, _INTO):
            for match in pattern.finditer(text):
                table = _split_table(match.group(1))
                if table and table not in tables:
                    tables.append(table)
        if not tables:
            return None
        writes = [_split_table(m.group(1)) for m in _INTO.finditer(text)]
        reads = [t for t in tables if t not in writes]
        columns = _column_refs(text, set(reads), schema)
        return SqlStatement(kind="select", reads=reads, writes=writes, columns=columns,
                            raw_head=text[:80])
    return None


def _column_refs(text: str, tables: set[str], schema: dict[str, set[str]]) -> list[str]:
    columns: set[str] = set()
    for table in tables:
        known = _table_columns(schema, table)
        for match in re.finditer(r"\b" + re.escape(table) + r"\.(" + _IDENT + r")\b", text,
                                 re.IGNORECASE):
            columns.add(f"{table}.{match.group(1).lower()}")
        bare = re.findall(r"(?<![\w.])(" + _IDENT + r")\b(?!\s*\()", text)
        reserved = {"select", "from", "where", "and", "or", "not", "null", "join", "on", "group",
                    "by", "order", "limit", "offset", "insert", "into", "values", "update", "set",
                    "delete", "create", "table", "as", "inner", "left", "right", "outer", "having",
                    "distinct", "count", "sum", "avg", "min", "max", "desc", "asc", "true", "false"}
        if len(tables) == 1 and known:
            for identifier in bare:
                lowered = identifier.lower()
                if lowered in known and lowered not in reserved:
                    columns.add(f"{table}.{lowered}")
    return sorted(columns)


def _balanced_body(text: str, open_index: int) -> str:
    depth = 0
    for index in range(open_index, len(text)):
        char = text[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return text[open_index + 1:index]
    return text[open_index + 1:]


def _split_top_level(body: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for char in body:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        if char == "," and depth == 0:
            parts.append("".join(current))
            current = []
            continue
        current.append(char)
    if current:
        parts.append("".join(current))
    return parts


@dataclass
class SchemaTable:
    name: str
    columns: dict[str, bool] = field(default_factory=dict)  # column -> nullable
    path: str = ""
    line: int = 0


def parse_migration(text: str) -> list[SqlStatement]:
    """Parse every statement in a migration file, in order."""
    statements: list[SqlStatement] = []
    for chunk in re.split(r";\s*(?:\n|$)", text):
        candidate = chunk.strip()
        if not candidate:
            continue
        parsed = parse_sql(candidate)
        if parsed is not None:
            statements.append(parsed)
    return statements


# ---------------------------------------------------------------------------
# Configuration keys
# ---------------------------------------------------------------------------

_KEY_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_.\-]*)\s*[:=]", re.MULTILINE)


def parse_config_keys(text: str, language: str) -> list[str]:
    """Extract key names only; values are never read into the analysis model."""
    keys: list[str] = []
    if language == "config-json":
        try:
            data = json.loads(text)
        except (json.JSONDecodeError, ValueError):
            return []
        if isinstance(data, dict):
            for key in data:
                keys.append(str(key))
                nested = data.get(key)
                if isinstance(nested, dict):
                    keys.extend(f"{key}.{child}" for child in nested)
        return sorted(set(keys))
    if language == "config-toml":
        import tomllib

        try:
            data = tomllib.loads(text)
        except (tomllib.TOMLDecodeError, ValueError):
            return []

        def walk(prefix: str, table: dict[str, Any]) -> None:
            for key, value in table.items():
                name = f"{prefix}.{key}" if prefix else str(key)
                keys.append(name)
                if isinstance(value, dict):
                    walk(name, value)

        walk("", data)
        return sorted(set(keys))
    if language in ("config-yaml", "env", "config-ini"):
        return sorted(set(_KEY_LINE.findall(text)))
    return []


_SECRET_LIKE = re.compile(r"(secret|password|passwd|token|api[_-]?key|credential|private[_-]?key)",
                          re.IGNORECASE)


def is_secret_key(key: str) -> bool:
    return bool(_SECRET_LIKE.search(key))


# ---------------------------------------------------------------------------
# OpenAPI
# ---------------------------------------------------------------------------


@dataclass
class ApiOperation:
    method: str
    path: str
    request_required: list[str] = field(default_factory=list)
    request_properties: dict[str, str] = field(default_factory=dict)
    response_properties: dict[str, dict[str, str]] = field(default_factory=dict)
    security_required: bool = False
    service: str = ""
    api_version: str = ""

    @property
    def qualname(self) -> str:
        from .services import scoped_endpoint_qualname

        return scoped_endpoint_qualname(
            self.method, self.path, service=self.service, api_version=self.api_version
        )


def _resolve_schema(spec: dict[str, Any], schema: Any, depth: int = 0) -> dict[str, str]:
    if depth > 6 or not isinstance(schema, dict):
        return {}
    if "$ref" in schema and isinstance(schema["$ref"], str):
        ref = schema["$ref"].lstrip("#/").split("/")
        target: Any = spec
        for part in ref:
            if not isinstance(target, dict):
                return {}
            target = target.get(part)
        return _resolve_schema(spec, target, depth + 1)
    properties = schema.get("properties")
    if isinstance(properties, dict):
        return {str(name): str(value.get("type", "object")) if isinstance(value, dict) else "object"
                for name, value in properties.items()}
    return {}


def parse_openapi(text: str) -> dict[str, ApiOperation]:
    """Parse an OpenAPI 3.x or Swagger 2.0 document in JSON.

    YAML is not parsed in this release; callers report that as a limitation
    rather than guessing at semantics.
    """
    try:
        spec = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return {}
    if not isinstance(spec, dict):
        return {}
    paths = spec.get("paths")
    if not isinstance(paths, dict):
        return {}
    operations: dict[str, ApiOperation] = {}
    for path, item in sorted(paths.items()):
        if not isinstance(item, dict):
            continue
        for method, operation in sorted(item.items()):
            if method.lower() not in {"get", "put", "post", "delete", "patch", "head", "options"}:
                continue
            if not isinstance(operation, dict):
                continue
            required: list[str] = []
            properties: dict[str, str] = {}
            body = operation.get("requestBody")
            if isinstance(body, dict):
                content = body.get("content")
                if isinstance(content, dict):
                    for _media, media in sorted(content.items()):
                        if isinstance(media, dict):
                            schema = media.get("schema")
                            resolved = _resolve_schema(spec, schema)
                            properties.update(resolved)
                            if isinstance(schema, dict):
                                req = schema.get("required")
                                if isinstance(req, list):
                                    required.extend(str(r) for r in req)
            parameters = item.get("parameters")
            if isinstance(parameters, list):
                for parameter in parameters:
                    if not isinstance(parameter, dict):
                        continue
                    if parameter.get("in") == "body" and isinstance(parameter.get("schema"), dict):
                        properties.update(_resolve_schema(spec, parameter["schema"]))
                        req = parameter["schema"].get("required")
                        if isinstance(req, list):
                            required.extend(str(r) for r in req)
            responses: dict[str, dict[str, str]] = {}
            if isinstance(operation.get("responses"), dict):
                for code, response in sorted(operation["responses"].items()):
                    if not isinstance(response, dict):
                        continue
                    if isinstance(response.get("schema"), dict):  # Swagger 2.0
                        responses[str(code)] = _resolve_schema(spec, response["schema"])
                        continue
                    content = response.get("content")
                    if isinstance(content, dict):
                        for _media, media in sorted(content.items()):
                            if isinstance(media, dict):
                                responses[str(code)] = _resolve_schema(spec, media.get("schema"))
                                break
                    else:
                        responses[str(code)] = {}
            doc_service = str(spec.get("x-butterfly-service") or "").strip()
            doc_version = str(spec.get("x-butterfly-api-version") or "").strip()
            operation_model = ApiOperation(
                method=method.lower(),
                path=path,
                request_required=sorted(set(required)),
                request_properties=properties,
                response_properties=responses,
                security_required=bool(operation.get("security") or spec.get("security")),
                service=str(operation.get("x-butterfly-service") or doc_service).strip(),
                api_version=doc_version,
            )
            operations[operation_model.qualname] = operation_model
    return operations


@dataclass
class ContractChange:
    kind: str  # endpoint_removed | endpoint_added | required_field_added | ...
    endpoint: str
    detail: str
    breaking: bool


def diff_openapi(old: dict[str, ApiOperation], new: dict[str, ApiOperation]) -> list[ContractChange]:
    changes: list[ContractChange] = []
    for key in sorted(set(old) - set(new)):
        changes.append(ContractChange("endpoint_removed", key,
                                      "operation is no longer declared", breaking=True))
    for key in sorted(set(new) - set(old)):
        changes.append(ContractChange("endpoint_added", key, "new operation declared",
                                      breaking=False))
    for key in sorted(set(old) & set(new)):
        before, after = old[key], new[key]
        added_required = sorted(set(after.request_required) - set(before.request_required))
        if added_required:
            changes.append(ContractChange(
                "required_request_field_added", key,
                "newly required request field(s): " + ", ".join(added_required), breaking=True))
        removed_response: dict[str, list[str]] = {}
        for code, properties in sorted(before.response_properties.items()):
            now = after.response_properties.get(code, {})
            gone = sorted(set(properties) - set(now))
            if gone:
                removed_response[code] = gone
        if removed_response:
            flattened = "; ".join(f"{code}: {', '.join(names)}"
                                  for code, names in sorted(removed_response.items()))
            changes.append(ContractChange(
                "response_field_removed", key,
                f"response field(s) removed ({flattened})", breaking=True))
        if before.security_required != after.security_required:
            changes.append(ContractChange(
                "authentication_requirement_changed", key,
                f"security requirement {before.security_required} -> {after.security_required}",
                breaking=after.security_required))
        narrowed = sorted(
            f"{name}: {before.request_properties[name]} -> {after.request_properties[name]}"
            for name in set(before.request_properties) & set(after.request_properties)
            if before.request_properties[name] != after.request_properties[name]
        )
        if narrowed:
            changes.append(ContractChange(
                "request_type_changed", key,
                "request type change(s): " + "; ".join(narrowed), breaking=True))
    return sorted(changes, key=lambda c: (c.kind, c.endpoint, c.detail))


# ---------------------------------------------------------------------------
# Declared business workflows
# ---------------------------------------------------------------------------


@dataclass
class WorkflowDeclaration:
    id: str
    name: str
    criticality: str
    members: list[str] = field(default_factory=list)
    description: str = ""


def parse_workflows(data: Any) -> list[WorkflowDeclaration]:
    """Validate a workflows manifest. Invalid entries are an error, not ignored."""
    from .errors import ConfigError

    if isinstance(data, dict):
        entries = data.get("workflows", [])
    else:
        entries = data
    if not isinstance(entries, list):
        raise ConfigError("workflows manifest must contain a 'workflows' list")
    declarations: list[WorkflowDeclaration] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise ConfigError(f"workflow #{index} must be an object")
        identifier = entry.get("id")
        if not isinstance(identifier, str) or not identifier.strip():
            raise ConfigError(f"workflow #{index} is missing a non-empty 'id'")
        if identifier in seen:
            raise ConfigError(f"duplicate workflow id: {identifier}")
        seen.add(identifier)
        members = entry.get("members", [])
        if not isinstance(members, list) or not all(isinstance(m, str) and m for m in members):
            raise ConfigError(f"workflow '{identifier}' members must be a list of strings")
        criticality = entry.get("criticality", "normal")
        if criticality not in {"low", "normal", "high", "critical"}:
            raise ConfigError(
                f"workflow '{identifier}' criticality must be low|normal|high|critical")
        declarations.append(
            WorkflowDeclaration(
                id=identifier,
                name=str(entry.get("name", identifier)),
                criticality=criticality,
                members=sorted(set(members)),
                description=str(entry.get("description", "")),
            )
        )
    return sorted(declarations, key=lambda d: d.id)
