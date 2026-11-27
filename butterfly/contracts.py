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
_ALTER_ADD = re.compile(
    r"^\s*ALTER\s+TABLE\s+(" + _QUALIFIED + r")\s+ADD\s+(?:COLUMN\s+)?(" + _IDENT + r")(?:\s+(.*))?$",
    re.IGNORECASE | re.DOTALL,
)
_ALTER_DROP = re.compile(
    r"^\s*ALTER\s+TABLE\s+(" + _QUALIFIED + r")\s+DROP\s+(?:COLUMN\s+)?(" + _IDENT + r")",
    re.IGNORECASE,
)
_ALTER_RENAME_COL = re.compile(
    r"^\s*ALTER\s+TABLE\s+(" + _QUALIFIED + r")\s+RENAME\s+(?:COLUMN\s+)?(" + _IDENT + r")\s+TO\s+(" + _IDENT + r")",
    re.IGNORECASE,
)
_ALTER_RENAME_TBL = re.compile(
    r"^\s*ALTER\s+TABLE\s+(" + _QUALIFIED + r")\s+RENAME\s+TO\s+(" + _QUALIFIED + r")",
    re.IGNORECASE,
)
_ALTER_COL_MOD = re.compile(
    r"^\s*ALTER\s+TABLE\s+(" + _QUALIFIED + r")\s+ALTER\s+(?:COLUMN\s+)?(" + _IDENT + r")\s+(.*)$",
    re.IGNORECASE | re.DOTALL,
)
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

    alter_rename_col = _ALTER_RENAME_COL.match(text)
    if alter_rename_col:
        table = _split_table(alter_rename_col.group(1))
        old_col = alter_rename_col.group(2).lower()
        new_col = alter_rename_col.group(3).lower()
        return SqlStatement(
            kind="rename_column",
            writes=[table],
            columns=[f"{table}.{old_col}", f"{table}.{new_col}"],
            create_columns=[(table, new_col, True)],
            raw_head=text[:80],
        )
    alter_rename_tbl = _ALTER_RENAME_TBL.match(text)
    if alter_rename_tbl:
        old_tbl = _split_table(alter_rename_tbl.group(1))
        new_tbl = _split_table(alter_rename_tbl.group(2))
        return SqlStatement(
            kind="rename_table",
            reads=[old_tbl],
            writes=[new_tbl],
            raw_head=text[:80],
        )
    alter_col = _ALTER_COL_MOD.match(text)
    if alter_col:
        table = _split_table(alter_col.group(1))
        col = alter_col.group(2).lower()
        rest = alter_col.group(3).upper()
        nullable = "SET NOT NULL" not in rest
        return SqlStatement(
            kind="alter_column",
            writes=[table],
            columns=[f"{table}.{col}"],
            create_columns=[(table, col, nullable)],
            raw_head=text[:80],
        )
    alter_add = _ALTER_ADD.match(text)
    if alter_add:
        table = _split_table(alter_add.group(1))
        column = alter_add.group(2).lower()
        tail = (alter_add.group(3) or "").upper()
        nullable = "NOT NULL" not in tail or "DEFAULT" in tail
        return SqlStatement(
            kind="alter_table",
            writes=[table],
            columns=[f"{table}.{column}"],
            create_columns=[(table, column, nullable)],
            raw_head=text[:80],
        )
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


def track_migration_sequence(migrations: list[tuple[str, list[SqlStatement]]]) -> dict[str, Any]:
    """Build static schema progression across sorted migration files.

    Never inspects live databases; reports explicit caveat that live state is unknown.
    """
    tables: dict[str, dict[str, bool]] = {}
    breaking_transitions: list[dict[str, Any]] = []
    for path, stmts in sorted(migrations, key=lambda item: item[0]):
        for stmt in stmts:
            if stmt.kind == "create_table":
                for tbl, col, nullable in stmt.create_columns:
                    tables.setdefault(tbl, {})[col] = nullable
            elif stmt.kind == "alter_table":
                if stmt.create_columns:
                    for tbl, col, nullable in stmt.create_columns:
                        tables.setdefault(tbl, {})[col] = nullable
                        if not nullable:
                            breaking_transitions.append({
                                "path": path,
                                "kind": "non_nullable_column_added",
                                "target": f"{tbl}.{col}",
                                "detail": "added NOT NULL column without default may reject existing rows",
                            })
                elif "DROP" in stmt.raw_head.upper():
                    for col_qual in stmt.columns:
                        tbl, _, col = col_qual.partition(".")
                        if tbl in tables:
                            tables[tbl].pop(col, None)
                        breaking_transitions.append({
                            "path": path,
                            "kind": "column_dropped",
                            "target": col_qual,
                            "detail": "column dropped in migration; readers may fail",
                        })
            elif stmt.kind == "rename_column":
                if len(stmt.columns) == 2:
                    old_q, new_q = stmt.columns
                    tbl, _, old_c = old_q.partition(".")
                    _, _, new_c = new_q.partition(".")
                    if tbl in tables and old_c in tables[tbl]:
                        tables[tbl][new_c] = tables[tbl].pop(old_c)
                    breaking_transitions.append({
                        "path": path,
                        "kind": "column_renamed",
                        "target": f"{old_q} -> {new_q}",
                        "detail": "column renamed in migration; old queries break",
                    })
            elif stmt.kind == "rename_table":
                old_t = stmt.reads[0] if stmt.reads else ""
                new_t = stmt.writes[0] if stmt.writes else ""
                if old_t in tables:
                    tables[new_t] = tables.pop(old_t)
                breaking_transitions.append({
                    "path": path,
                    "kind": "table_renamed",
                    "target": f"{old_t} -> {new_t}",
                    "detail": "table renamed in migration",
                })
            elif stmt.kind == "drop_table":
                for tbl in stmt.writes:
                    tables.pop(tbl, None)
                    breaking_transitions.append({
                        "path": path,
                        "kind": "table_dropped",
                        "target": tbl,
                        "detail": "table dropped in migration",
                    })
            elif stmt.kind == "alter_column":
                for tbl, col, nullable in stmt.create_columns:
                    if not nullable:
                        breaking_transitions.append({
                            "path": path,
                            "kind": "column_not_null_enforced",
                            "target": f"{tbl}.{col}",
                            "detail": "SET NOT NULL constraint added statically",
                        })
    return {
        "migration_count": len(migrations),
        "tables_declared": {k: sorted(v) for k, v in sorted(tables.items())},
        "breaking_transitions": breaking_transitions,
        "live_db_note": "Derived strictly from static SQL/migration files; live database state is unknown.",
    }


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
    request_nullable: dict[str, bool] = field(default_factory=dict)
    request_enums: dict[str, tuple[str, ...]] = field(default_factory=dict)
    parameters: dict[str, dict[str, Any]] = field(default_factory=dict)
    response_properties: dict[str, dict[str, str]] = field(default_factory=dict)
    response_nullable: dict[str, dict[str, bool]] = field(default_factory=dict)
    response_enums: dict[str, dict[str, tuple[str, ...]]] = field(default_factory=dict)
    security_required: bool = False
    service: str = ""
    api_version: str = ""

    @property
    def qualname(self) -> str:
        from .services import scoped_endpoint_qualname

        return scoped_endpoint_qualname(
            self.method, self.path, service=self.service, api_version=self.api_version
        )


def _schema_signature(
    spec: dict[str, Any],
    schema: Any,
    depth: int = 0,
    seen_refs: frozenset[str] = frozenset(),
) -> tuple[dict[str, str], dict[str, bool], dict[str, tuple[str, ...]]]:
    """Extract property types, nullability, and enums with explicit cycle protection."""
    if depth > 8 or not isinstance(schema, dict):
        return {}, {}, {}
    if "$ref" in schema and isinstance(schema["$ref"], str):
        ref_str = schema["$ref"]
        if ref_str in seen_refs:
            return {}, {}, {}
        ref = ref_str.lstrip("#/").split("/")
        target: Any = spec
        for part in ref:
            if not isinstance(target, dict):
                return {}, {}, {}
            target = target.get(part)
        return _schema_signature(spec, target, depth + 1, seen_refs | {ref_str})
    types: dict[str, str] = {}
    nulls: dict[str, bool] = {}
    enums: dict[str, tuple[str, ...]] = {}
    properties = schema.get("properties")
    if isinstance(properties, dict):
        for name, val in properties.items():
            key = str(name)
            if isinstance(val, dict):
                if "$ref" in val:
                    sub_t, _sub_n, sub_e = _schema_signature(spec, val, depth + 1, seen_refs)
                    types[key] = f"object({len(sub_t)})" if sub_t else str(val["$ref"].rsplit("/", 1)[-1])
                    for sk, sv in sub_e.items():
                        enums[f"{key}.{sk}"] = sv
                else:
                    types[key] = str(val.get("type", "object"))
                nulls[key] = bool(val.get("nullable", False))
                if isinstance(val.get("enum"), list):
                    enums[key] = tuple(str(x) for x in val["enum"])
            else:
                types[key] = "object"
                nulls[key] = False
    return types, nulls, enums


def _resolve_schema(
    spec: dict[str, Any],
    schema: Any,
    depth: int = 0,
    seen_refs: frozenset[str] = frozenset(),
) -> dict[str, str]:
    types, _nulls, _enums = _schema_signature(spec, schema, depth, seen_refs)
    return types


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
            req_nulls: dict[str, bool] = {}
            req_enums: dict[str, tuple[str, ...]] = {}
            op_params: dict[str, dict[str, Any]] = {}
            body = operation.get("requestBody")
            if isinstance(body, dict):
                content = body.get("content")
                if isinstance(content, dict):
                    for _media, media in sorted(content.items()):
                        if isinstance(media, dict):
                            schema = media.get("schema")
                            r_t, r_n, r_e = _schema_signature(spec, schema)
                            properties.update(r_t)
                            req_nulls.update(r_n)
                            req_enums.update(r_e)
                            if isinstance(schema, dict):
                                req = schema.get("required")
                                if isinstance(req, list):
                                    required.extend(str(r) for r in req)
            for param_source in (item.get("parameters"), operation.get("parameters")):
                if isinstance(param_source, list):
                    for parameter in param_source:
                        if not isinstance(parameter, dict):
                            continue
                        if parameter.get("in") == "body" and isinstance(parameter.get("schema"), dict):
                            r_t, r_n, r_e = _schema_signature(spec, parameter["schema"])
                            properties.update(r_t)
                            req_nulls.update(r_n)
                            req_enums.update(r_e)
                            req = parameter["schema"].get("required")
                            if isinstance(req, list):
                                required.extend(str(r) for r in req)
                        elif isinstance(parameter.get("name"), str):
                            pname = f"{parameter.get('in', 'query')}:{parameter['name']}"
                            pschema = parameter.get("schema") if isinstance(parameter.get("schema"), dict) else {}
                            op_params[pname] = {
                                "required": bool(parameter.get("required", False)),
                                "type": str(pschema.get("type") or parameter.get("type") or "string"),
                            }
            responses: dict[str, dict[str, str]] = {}
            resp_nulls: dict[str, dict[str, bool]] = {}
            resp_enums: dict[str, dict[str, tuple[str, ...]]] = {}
            if isinstance(operation.get("responses"), dict):
                for code, response in sorted(operation["responses"].items()):
                    if not isinstance(response, dict):
                        continue
                    if isinstance(response.get("schema"), dict):  # Swagger 2.0
                        rt, rn, re_map = _schema_signature(spec, response["schema"])
                        responses[str(code)] = rt
                        resp_nulls[str(code)] = rn
                        resp_enums[str(code)] = re_map
                        continue
                    content = response.get("content")
                    if isinstance(content, dict):
                        for _media, media in sorted(content.items()):
                            if isinstance(media, dict):
                                rt, rn, re_map = _schema_signature(spec, media.get("schema"))
                                responses[str(code)] = rt
                                resp_nulls[str(code)] = rn
                                resp_enums[str(code)] = re_map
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
                request_nullable=req_nulls,
                request_enums=req_enums,
                parameters=op_params,
                response_properties=responses,
                response_nullable=resp_nulls,
                response_enums=resp_enums,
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
        # Status code removals (e.g. 200 or 201 dropped)
        removed_codes = sorted(set(before.response_properties) - set(after.response_properties))
        if removed_codes:
            changes.append(ContractChange(
                "response_status_removed", key,
                "removed response status code(s): " + ", ".join(removed_codes), breaking=True))
        # Enum value removals in request or response schemas
        enum_drops: list[str] = []
        for fname in sorted(set(before.request_enums) & set(after.request_enums)):
            lost = sorted(set(before.request_enums[fname]) - set(after.request_enums[fname]))
            if lost:
                enum_drops.append(f"request.{fname} dropped {', '.join(lost)}")
        for code in sorted(set(before.response_enums) & set(after.response_enums)):
            b_e = before.response_enums[code]
            a_e = after.response_enums[code]
            for fname in sorted(set(b_e) & set(a_e)):
                lost = sorted(set(b_e[fname]) - set(a_e[fname]))
                if lost:
                    enum_drops.append(f"response[{code}].{fname} dropped {', '.join(lost)}")
        if enum_drops:
            changes.append(ContractChange(
                "enum_value_removed", key, "; ".join(enum_drops), breaking=True))
        # Nullability regressions (request nullable became non-nullable, or response became nullable)
        null_breaks: list[str] = []
        for fname in sorted(set(before.request_nullable) & set(after.request_nullable)):
            if before.request_nullable[fname] and not after.request_nullable[fname]:
                null_breaks.append(f"request.{fname}: nullable -> required non-null")
        for code in sorted(set(before.response_nullable) & set(after.response_nullable)):
            bn = before.response_nullable[code]
            an = after.response_nullable[code]
            for fname in sorted(set(bn) & set(an)):
                if not bn[fname] and an[fname]:
                    null_breaks.append(f"response[{code}].{fname}: non-null -> nullable")
        if null_breaks:
            changes.append(ContractChange(
                "nullability_changed", key, "; ".join(null_breaks), breaking=True))
        # Parameter additions / type changes
        param_breaks: list[str] = []
        for pname, pmeta in sorted(after.parameters.items()):
            old_meta = before.parameters.get(pname)
            if old_meta is None:
                if pmeta.get("required"):
                    param_breaks.append(f"required parameter added ({pname})")
            else:
                if not old_meta.get("required") and pmeta.get("required"):
                    param_breaks.append(f"parameter became required ({pname})")
                if old_meta.get("type") != pmeta.get("type"):
                    param_breaks.append(f"parameter type changed ({pname}: {old_meta.get('type')} -> {pmeta.get('type')})")
        if param_breaks:
            changes.append(ContractChange(
                "parameter_breaking_change", key, "; ".join(param_breaks), breaking=True))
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
