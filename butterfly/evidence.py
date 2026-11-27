"""Bounded non-executing runtime evidence ingestion, validation, and snapshot matching.

Butterfly imports static exports of runtime telemetry and coverage artifacts
(OpenTelemetry span JSON, Python coverage JSON, LCOV, Istanbul/V8 coverage,
service dependency graphs, or native evidence envelopes) without executing
analyzed repository code and without opening network connections.

Security and honesty guarantees:
* Strict size (16 MiB), record (50,000), and nesting depth (32) bounds.
* Path traversal rejection and repository-root containment.
* Secret-key redaction and ANSI/bidi sanitization on imported metadata.
* Snapshot compatibility classification: ``STALE`` or ``REJECTED`` artifacts
  remain visible in diagnostics but are excluded from authoritative fusion.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any

from .config import CONFIG_DIR, EVIDENCE_FILE
from .contracts import is_secret_key
from .errors import ButterflyError
from .source import Snapshot
from .util import redact_secrets, sanitize, stable_digest, to_posix

EVIDENCE_SCHEMA_VERSION = 1
MAX_EVIDENCE_FILE_BYTES = 16 * 1024 * 1024
MAX_EVIDENCE_RECORDS = 50_000
MAX_JSON_DEPTH = 32

COMPAT_MATCHED = "MATCHED"
COMPAT_PARTIAL = "PARTIALLY_MAPPED"
COMPAT_STALE = "STALE"
COMPAT_UNVERIFIED = "UNVERIFIED"
COMPAT_REJECTED = "REJECTED"

AUTHORITATIVE_COMPAT = frozenset({COMPAT_MATCHED, COMPAT_PARTIAL})
VALID_EVIDENCE_FORMATS = (
    "auto",
    "native",
    "otel",
    "coverage-json",
    "lcov",
    "istanbul",
    "service-deps",
)
VALID_RECORD_KINDS = frozenset(
    {"call", "service_dep", "endpoint_call", "coverage"}
)

_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")


class EvidenceError(ButterflyError):
    """Invalid, oversized, malformed, or unsafe evidence artifact."""

    code = "E_EVIDENCE"
    exit_code = 2

    def __init__(self, message: str, *, code: str = "E_EVIDENCE",
                 detail: str = "", hint: str = "") -> None:
        super().__init__(message, detail=detail or None, hint=hint or None)
        self.code = code


@dataclass
class EvidenceRecord:
    """Normalized runtime or test-coverage observation."""

    kind: str  # "call" | "service_dep" | "endpoint_call" | "coverage"
    src: str = ""
    dst: str = ""
    file: str = ""
    line: int = 0
    lines: list[int] = field(default_factory=list)
    functions: list[str] = field(default_factory=list)
    test_file: str = ""
    service: str = ""
    target_service: str = ""
    endpoint: str = ""
    protocol: str = ""
    count: int = 1
    attributes: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"kind": self.kind}
        if self.src:
            payload["src"] = self.src
        if self.dst:
            payload["dst"] = self.dst
        if self.file:
            payload["file"] = self.file
        if self.line:
            payload["line"] = self.line
        if self.lines:
            payload["lines"] = list(self.lines)
        if self.functions:
            payload["functions"] = list(self.functions)
        if self.test_file:
            payload["test_file"] = self.test_file
        if self.service:
            payload["service"] = self.service
        if self.target_service:
            payload["target_service"] = self.target_service
        if self.endpoint:
            payload["endpoint"] = self.endpoint
        if self.protocol:
            payload["protocol"] = self.protocol
        if self.count != 1:
            payload["count"] = self.count
        if self.attributes:
            payload["attributes"] = dict(self.attributes)
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EvidenceRecord":
        return cls(
            kind=str(data.get("kind") or "coverage"),
            src=str(data.get("src") or ""),
            dst=str(data.get("dst") or ""),
            file=str(data.get("file") or ""),
            line=int(data.get("line") or 0),
            lines=[int(x) for x in (data.get("lines") or [])],
            functions=[str(x) for x in (data.get("functions") or [])],
            test_file=str(data.get("test_file") or ""),
            service=str(data.get("service") or ""),
            target_service=str(data.get("target_service") or ""),
            endpoint=str(data.get("endpoint") or ""),
            protocol=str(data.get("protocol") or ""),
            count=max(1, int(data.get("count") or 1)),
            attributes=dict(data.get("attributes") or {}),
        )


@dataclass
class EvidenceBundle:
    """Validated evidence artifact with deterministic identity and provenance."""

    evidence_id: str
    schema_version: int
    format: str
    source_kind: str
    label: str
    source_path: str
    git_sha: str = ""
    file_hashes: dict[str, str] = field(default_factory=dict)
    records: list[EvidenceRecord] = field(default_factory=list)
    diagnostics: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "schema_version": self.schema_version,
            "format": self.format,
            "source_kind": self.source_kind,
            "label": self.label,
            "source_path": self.source_path,
            "git_sha": self.git_sha,
            "file_hashes": dict(sorted(self.file_hashes.items())),
            "record_count": len(self.records),
            "records": [r.to_dict() for r in self.records],
            "diagnostics": list(self.diagnostics),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EvidenceBundle":
        return cls(
            evidence_id=str(data.get("evidence_id") or ""),
            schema_version=int(data.get("schema_version") or 1),
            format=str(data.get("format") or "native"),
            source_kind=str(data.get("source_kind") or "runtime_observed"),
            label=str(data.get("label") or ""),
            source_path=str(data.get("source_path") or ""),
            git_sha=str(data.get("git_sha") or ""),
            file_hashes={str(k): str(v) for k, v in (data.get("file_hashes") or {}).items()},
            records=[EvidenceRecord.from_dict(r) for r in (data.get("records") or [])],
            diagnostics=[str(d) for d in (data.get("diagnostics") or [])],
        )


def evidence_path(root: str) -> str:
    return os.path.join(os.path.abspath(root), CONFIG_DIR, EVIDENCE_FILE)


def _check_json_depth(value: Any, max_depth: int = MAX_JSON_DEPTH) -> None:
    stack: list[tuple[Any, int]] = [(value, 1)]
    while stack:
        cur, depth = stack.pop()
        if depth > max_depth:
            raise EvidenceError(
                f"evidence JSON exceeds max nesting depth ({max_depth})",
                code="E_EVIDENCE_DEPTH",
                hint="flatten deeply nested telemetry before importing",
            )
        if isinstance(cur, dict):
            for v in cur.values():
                if isinstance(v, (dict, list)):
                    stack.append((v, depth + 1))
        elif isinstance(cur, list):
            for v in cur:
                if isinstance(v, (dict, list)):
                    stack.append((v, depth + 1))


_SECRET_ATTR_TOKENS = (
    "authorization",
    "cookie",
    "token",
    "secret",
    "password",
    "passwd",
    "api_key",
    "apikey",
    "credential",
    "private_key",
    "bearer",
)


def _as_int(val: Any, *, field: str = "value", default: int | None = None) -> int:
    if isinstance(val, bool) or val is None:
        if default is not None:
            return default
        raise EvidenceError(f"invalid integer for {field}: {val!r}", code="E_EVIDENCE_SCHEMA")
    try:
        return int(val)
    except (TypeError, ValueError) as exc:
        if default is not None:
            return default
        raise EvidenceError(f"invalid integer for {field}: {val!r}", code="E_EVIDENCE_SCHEMA") from exc


def _is_sensitive_attr_key(key: str) -> bool:
    low = key.lower()
    if is_secret_key(key):
        return True
    parts = [p for p in re.split(r"[.\-_/]+", low) if p]
    return any(tok in low or tok in parts for tok in _SECRET_ATTR_TOKENS)


def _sanitize_attributes(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    for key in sorted(str(k) for k in raw):
        clean_key = sanitize(key, 80)
        val = raw[key]
        if _is_sensitive_attr_key(clean_key):
            out[clean_key] = "[REDACTED]"
        elif isinstance(val, (str, int, float, bool)) or val is None:
            out[clean_key] = redact_secrets(sanitize(str(val), 180)) if isinstance(val, str) else val
    return out


def normalize_repo_path(raw: str, repo_root: str) -> tuple[str, bool]:
    """Normalize a path from external telemetry/coverage into a safe repo-relative POSIX path.

    Returns ``(normalized_path, is_valid_relative)``. Rejects path traversal
    (``..``) and unstripped external absolute paths without throwing.
    """
    text = sanitize(str(raw or "").strip(), 400).replace("\\", "/")
    if not text:
        return "", False
    root_norm = to_posix(os.path.abspath(repo_root)).rstrip("/")
    if text.lower().startswith(root_norm.lower() + "/"):
        text = text[len(root_norm) + 1 :]
    elif text.lower() == root_norm.lower():
        return "", False
    while text.startswith("./"):
        text = text[2:]
    if text.startswith("/") or _WINDOWS_DRIVE_RE.match(text):
        return "", False
    parts = [p for p in text.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return "", False
    return "/".join(parts), True


def _detect_format(text: str, parsed_json: Any) -> str:
    if parsed_json is None:
        for line in text.splitlines()[:30]:
            s = line.strip()
            if s.startswith(("TN:", "SF:", "DA:", "FN:", "end_of_record")):
                return "lcov"
        raise EvidenceError(
            "could not detect evidence format (expected JSON or LCOV)",
            code="E_EVIDENCE_FORMAT",
            hint="pass --type explicitly (native, otel, coverage-json, lcov, istanbul, service-deps)",
        )
    if isinstance(parsed_json, dict):
        if "resourceSpans" in parsed_json or "spans" in parsed_json:
            return "otel"
        if "records" in parsed_json and (
            "schema_version" in parsed_json or "source_kind" in parsed_json
        ):
            return "native"
        if "dependencies" in parsed_json or (
            "edges" in parsed_json and isinstance(parsed_json.get("edges"), list)
        ):
            return "service-deps"
        if "files" in parsed_json and isinstance(parsed_json.get("files"), dict):
            return "coverage-json"
        if parsed_json and all(
            isinstance(v, dict) and ("statementMap" in v or "fnMap" in v or "s" in v)
            for v in parsed_json.values()
        ):
            return "istanbul"
    elif isinstance(parsed_json, list):
        if not parsed_json or isinstance(parsed_json[0], dict):
            first = parsed_json[0] if parsed_json else {}
            if "traceId" in first or "spanId" in first or "attributes" in first:
                return "otel"
            if "caller" in first or "callee" in first or "src" in first:
                return "service-deps"
    raise EvidenceError(
        "unrecognized evidence JSON structure",
        code="E_EVIDENCE_SCHEMA",
        hint="use --type native|otel|coverage-json|lcov|istanbul|service-deps",
    )


def _attr_map(span: dict[str, Any]) -> dict[str, Any]:
    raw = span.get("attributes")
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, list):
        out: dict[str, Any] = {}
        for item in raw:
            if not isinstance(item, dict) or "key" not in item:
                continue
            val = item.get("value")
            if isinstance(val, dict):
                for vk in ("stringValue", "intValue", "boolValue", "doubleValue"):
                    if vk in val:
                        val = val[vk]
                        break
            out[str(item["key"])] = val
        return out
    return {}


def _parse_native(
    data: Any,
    repo_root: str,
    diagnostics: list[str],
) -> tuple[str, str, dict[str, str], list[EvidenceRecord]]:
    if not isinstance(data, dict):
        raise EvidenceError("native evidence must be a JSON object", code="E_EVIDENCE_SCHEMA")
    sv = data.get("schema_version", 1)
    if sv != 1:
        raise EvidenceError(
            f"unsupported native evidence schema_version {sv!r}",
            code="E_EVIDENCE_SCHEMA",
            hint="expected schema_version: 1",
        )
    source_kind = sanitize(str(data.get("source_kind") or "runtime_observed"), 40)
    snap = data.get("snapshot") or {}
    if not isinstance(snap, dict):
        raise EvidenceError("native evidence 'snapshot' must be an object", code="E_EVIDENCE_SCHEMA")
    git_sha = sanitize(str(snap.get("git_sha") or snap.get("commit") or ""), 64)
    raw_hashes = snap.get("file_hashes") or {}
    if not isinstance(raw_hashes, dict):
        raise EvidenceError("native evidence 'file_hashes' must be an object", code="E_EVIDENCE_SCHEMA")
    file_hashes: dict[str, str] = {}
    for k, v in raw_hashes.items():
        norm, ok = normalize_repo_path(str(k), repo_root)
        if not ok:
            diagnostics.append(f"rejected unsafe file hash path: {sanitize(str(k), 120)}")
            continue
        file_hashes[norm] = sanitize(str(v), 128)

    raw_records = data.get("records")
    if not isinstance(raw_records, list):
        raise EvidenceError("native evidence requires 'records' list", code="E_EVIDENCE_SCHEMA")
    if len(raw_records) > MAX_EVIDENCE_RECORDS:
        raise EvidenceError(
            f"evidence exceeds max records ({MAX_EVIDENCE_RECORDS})",
            code="E_EVIDENCE_LIMIT",
        )
    records: list[EvidenceRecord] = []
    for item in raw_records:
        if not isinstance(item, dict):
            raise EvidenceError("evidence record must be an object", code="E_EVIDENCE_SCHEMA")
        kind = str(item.get("kind") or "")
        if kind not in VALID_RECORD_KINDS:
            raise EvidenceError(
                f"unsupported evidence record kind {kind!r}",
                code="E_EVIDENCE_SCHEMA",
                hint=f"allowed kinds: {', '.join(sorted(VALID_RECORD_KINDS))}",
            )
        file_norm = ""
        if item.get("file"):
            file_norm, ok = normalize_repo_path(str(item["file"]), repo_root)
            if not ok:
                diagnostics.append(f"skipped unmapped/unsafe file path: {sanitize(str(item['file']), 120)}")
                continue
        test_norm = ""
        if item.get("test_file"):
            test_norm, ok_t = normalize_repo_path(str(item["test_file"]), repo_root)
            if not ok_t:
                test_norm = ""
        lines = sorted({n for n in (_as_int(x, field="lines") for x in (item.get("lines") or [])) if n > 0})
        records.append(
            EvidenceRecord(
                kind=kind,
                src=sanitize(redact_secrets(str(item.get("src") or "")), 200),
                dst=sanitize(redact_secrets(str(item.get("dst") or "")), 200),
                file=file_norm,
                line=max(0, _as_int(item.get("line"), field="line", default=0)),
                lines=lines[:5000],
                functions=[sanitize(str(f), 160) for f in (item.get("functions") or [])][:500],
                test_file=test_norm,
                service=sanitize(str(item.get("service") or ""), 120),
                target_service=sanitize(str(item.get("target_service") or ""), 120),
                endpoint=sanitize(redact_secrets(str(item.get("endpoint") or "")), 200),
                protocol=sanitize(str(item.get("protocol") or ""), 40),
                count=max(1, _as_int(item.get("count"), field="count", default=1)),
                attributes=_sanitize_attributes(item.get("attributes")),
            )
        )
    return source_kind, git_sha, file_hashes, records


def _parse_otel(
    data: Any,
    repo_root: str,
    diagnostics: list[str],
) -> tuple[str, str, dict[str, str], list[EvidenceRecord]]:
    spans: list[tuple[str, dict[str, Any]]] = []
    git_sha = ""
    if isinstance(data, dict) and "resourceSpans" in data:
        for rs in data.get("resourceSpans") or []:
            if not isinstance(rs, dict):
                continue
            res_attrs = _attr_map(rs.get("resource") or {})
            svc_default = str(res_attrs.get("service.name") or "")
            if not git_sha and res_attrs.get("vcs.commit.id"):
                git_sha = sanitize(str(res_attrs.get("vcs.commit.id")), 64)
            for ss in rs.get("scopeSpans") or rs.get("instrumentationLibrarySpans") or []:
                if not isinstance(ss, dict):
                    continue
                for sp in ss.get("spans") or []:
                    if isinstance(sp, dict):
                        spans.append((svc_default, sp))
    elif isinstance(data, dict) and isinstance(data.get("spans"), list):
        git_sha = sanitize(str(data.get("git_sha") or ""), 64)
        for sp in data["spans"]:
            if isinstance(sp, dict):
                spans.append((str(sp.get("service") or ""), sp))
    elif isinstance(data, list):
        for sp in data:
            if isinstance(sp, dict):
                spans.append((str(sp.get("service") or ""), sp))
    else:
        raise EvidenceError("invalid OTel JSON structure", code="E_EVIDENCE_SCHEMA")

    if len(spans) > MAX_EVIDENCE_RECORDS:
        raise EvidenceError(
            f"OTel spans exceed max records ({MAX_EVIDENCE_RECORDS})",
            code="E_EVIDENCE_LIMIT",
        )

    by_span_id: dict[str, tuple[str, dict[str, Any], dict[str, Any]]] = {}
    for svc_default, sp in spans:
        attrs = _attr_map(sp)
        svc = sanitize(str(attrs.get("service.name") or svc_default or ""), 120)
        sid = str(sp.get("spanId") or sp.get("span_id") or "")
        if sid:
            by_span_id[sid] = (svc, sp, attrs)

    records: list[EvidenceRecord] = []
    for svc_default, sp in spans:
        attrs = _attr_map(sp)
        svc = sanitize(str(attrs.get("service.name") or svc_default or ""), 120)
        peer_svc = sanitize(str(attrs.get("peer.service") or attrs.get("server.address") or ""), 120)
        method = sanitize(str(attrs.get("http.request.method") or attrs.get("http.method") or ""), 16).upper()
        route = sanitize(redact_secrets(str(attrs.get("http.route") or attrs.get("url.path") or attrs.get("http.target") or "")), 200)
        filepath_raw = str(attrs.get("code.filepath") or "")
        file_norm = ""
        if filepath_raw:
            file_norm, ok = normalize_repo_path(filepath_raw, repo_root)
            if not ok:
                diagnostics.append(f"unmapped OTel code.filepath: {sanitize(filepath_raw, 120)}")
        lineno = max(0, _as_int(attrs.get("code.lineno"), field="code.lineno", default=0))
        code_ns = sanitize(str(attrs.get("code.namespace") or ""), 120)
        code_fn = sanitize(str(attrs.get("code.function") or ""), 120)
        callee_sym = f"{code_ns}.{code_fn}".strip(".") if code_fn else ""

        if svc and peer_svc:
            endpoint = redact_secrets(f"{method} {route}".strip() if (method and route) else route)
            records.append(
                EvidenceRecord(
                    kind="endpoint_call" if endpoint else "service_dep",
                    src=redact_secrets(svc),
                    dst=endpoint or redact_secrets(peer_svc),
                    service=svc,
                    target_service=peer_svc,
                    endpoint=endpoint,
                    protocol=sanitize(str(attrs.get("rpc.system") or ("http" if route else "")), 40),
                    file=file_norm,
                    line=lineno,
                    attributes=_sanitize_attributes(attrs),
                )
            )
        parent_id = str(sp.get("parentSpanId") or sp.get("parent_span_id") or "")
        if callee_sym and parent_id and parent_id in by_span_id:
            p_svc, _p_sp, p_attrs = by_span_id[parent_id]
            p_ns = sanitize(str(p_attrs.get("code.namespace") or ""), 120)
            p_fn = sanitize(str(p_attrs.get("code.function") or ""), 120)
            caller_sym = f"{p_ns}.{p_fn}".strip(".") if p_fn else ""
            if caller_sym and caller_sym != callee_sym:
                records.append(
                    EvidenceRecord(
                        kind="call",
                        src=caller_sym,
                        dst=callee_sym,
                        file=file_norm,
                        line=lineno,
                        service=svc or p_svc,
                        attributes=_sanitize_attributes(attrs),
                    )
                )
        elif method and route:
            records.append(
                EvidenceRecord(
                    kind="endpoint_call",
                    src=svc or caller_label(sp),
                    dst=f"{method} {route}",
                    service=svc,
                    target_service=peer_svc,
                    endpoint=f"{method} {route}",
                    file=file_norm,
                    line=lineno,
                    attributes=_sanitize_attributes(attrs),
                )
            )
    return "runtime_observed", git_sha, {}, records


def caller_label(sp: dict[str, Any]) -> str:
    return sanitize(str(sp.get("name") or "span"), 120)


def _parse_coverage_json(
    data: Any,
    repo_root: str,
    diagnostics: list[str],
) -> tuple[str, str, dict[str, str], list[EvidenceRecord]]:
    if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
        raise EvidenceError("coverage-json must contain a 'files' object", code="E_EVIDENCE_SCHEMA")
    meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
    git_sha = sanitize(str(meta.get("git_sha") or data.get("git_sha") or ""), 64)
    records: list[EvidenceRecord] = []
    file_hashes: dict[str, str] = {}
    for raw_path, info in sorted(data["files"].items()):
        if len(records) >= MAX_EVIDENCE_RECORDS:
            raise EvidenceError("coverage records exceed maximum limit", code="E_EVIDENCE_LIMIT")
        if not isinstance(info, dict):
            continue
        norm, ok = normalize_repo_path(raw_path, repo_root)
        if not ok:
            diagnostics.append(f"unmapped coverage path skipped: {sanitize(raw_path, 120)}")
            continue
        if isinstance(info.get("hash"), str):
            file_hashes[norm] = sanitize(info["hash"], 128)
        executed = sorted({n for n in (_as_int(x, field="executed_lines") for x in (info.get("executed_lines") or [])) if n > 0})
        contexts = info.get("contexts")
        if isinstance(contexts, dict) and contexts:
            by_test: dict[str, list[int]] = {}
            for line_str, ctx_list in contexts.items():
                try:
                    lineno = int(line_str)
                except ValueError:
                    continue
                if not isinstance(ctx_list, list):
                    continue
                for ctx in ctx_list:
                    ctx_str = str(ctx or "").strip()
                    if not ctx_str:
                        continue
                    test_path = ctx_str.split("::", 1)[0].split("|", 1)[0].strip()
                    test_norm, ok_t = normalize_repo_path(test_path, repo_root)
                    if ok_t:
                        by_test.setdefault(test_norm, []).append(lineno)
            for tpath, tlines in sorted(by_test.items()):
                records.append(
                    EvidenceRecord(
                        kind="coverage",
                        file=norm,
                        lines=sorted(set(tlines))[:5000],
                        test_file=tpath,
                    )
                )
        if executed:
            records.append(
                EvidenceRecord(
                    kind="coverage",
                    file=norm,
                    lines=executed[:5000],
                )
            )
    return "test_coverage_observed", git_sha, file_hashes, records


def _parse_lcov(
    text: str,
    repo_root: str,
    diagnostics: list[str],
) -> tuple[str, str, dict[str, str], list[EvidenceRecord]]:
    records: list[EvidenceRecord] = []
    cur_file = ""
    cur_lines: list[int] = []
    cur_funcs: list[str] = []
    cur_test = ""
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("TN:"):
            cur_test = sanitize(line[3:].strip(), 160)
        elif line.startswith("SF:"):
            cur_file = line[3:].strip()
            cur_lines = []
            cur_funcs = []
        elif line.startswith("FNDA:"):
            rest = line[5:]
            parts = rest.split(",", 1)
            if len(parts) == 2:
                try:
                    hits = int(parts[0])
                except ValueError:
                    hits = 0
                if hits > 0 and parts[1].strip():
                    cur_funcs.append(sanitize(parts[1].strip(), 160))
        elif line.startswith("DA:"):
            parts = line[3:].split(",")
            if len(parts) >= 2:
                try:
                    lineno = int(parts[0])
                    hits = int(parts[1])
                except ValueError:
                    continue
                if hits > 0 and lineno > 0:
                    cur_lines.append(lineno)
        elif line == "end_of_record":
            if cur_file:
                norm, ok = normalize_repo_path(cur_file, repo_root)
                if ok:
                    test_norm, ok_t = normalize_repo_path(cur_test, repo_root) if cur_test else ("", False)
                    records.append(
                        EvidenceRecord(
                            kind="coverage",
                            file=norm,
                            lines=sorted(set(cur_lines))[:5000],
                            functions=sorted(set(cur_funcs))[:500],
                            test_file=test_norm if ok_t else "",
                        )
                    )
                else:
                    diagnostics.append(f"unmapped LCOV SF skipped: {sanitize(cur_file, 120)}")
            cur_file = ""
            cur_lines = []
            cur_funcs = []
        if len(records) > MAX_EVIDENCE_RECORDS:
            raise EvidenceError("LCOV exceeds max records", code="E_EVIDENCE_LIMIT")
    return "test_coverage_observed", "", {}, records


def _parse_istanbul(
    data: Any,
    repo_root: str,
    diagnostics: list[str],
) -> tuple[str, str, dict[str, str], list[EvidenceRecord]]:
    if not isinstance(data, dict):
        raise EvidenceError("istanbul coverage must be a JSON object", code="E_EVIDENCE_SCHEMA")
    records: list[EvidenceRecord] = []
    for key, entry in sorted(data.items()):
        if not isinstance(entry, dict):
            continue
        raw_path = str(entry.get("path") or key)
        norm, ok = normalize_repo_path(raw_path, repo_root)
        if not ok:
            diagnostics.append(f"unmapped istanbul path skipped: {sanitize(raw_path, 120)}")
            continue
        stmt_map = entry.get("statementMap") if isinstance(entry.get("statementMap"), dict) else {}
        stmt_hits = entry.get("s") if isinstance(entry.get("s"), dict) else {}
        lines: set[int] = set()
        for sid, hits in stmt_hits.items():
            if isinstance(hits, int) and hits > 0:
                loc = stmt_map.get(sid) or {}
                start = (loc.get("start") or {}) if isinstance(loc, dict) else {}
                ln = start.get("line")
                if isinstance(ln, int) and ln > 0:
                    lines.add(ln)
        fn_map = entry.get("fnMap") if isinstance(entry.get("fnMap"), dict) else {}
        fn_hits = entry.get("f") if isinstance(entry.get("f"), dict) else {}
        funcs: list[str] = []
        for fid, hits in fn_hits.items():
            if isinstance(hits, int) and hits > 0:
                meta = fn_map.get(fid)
                if isinstance(meta, dict) and meta.get("name"):
                    funcs.append(sanitize(str(meta["name"]), 160))
        if lines or funcs:
            records.append(
                EvidenceRecord(
                    kind="coverage",
                    file=norm,
                    lines=sorted(lines)[:5000],
                    functions=sorted(set(funcs))[:500],
                )
            )
        if len(records) > MAX_EVIDENCE_RECORDS:
            raise EvidenceError("istanbul coverage exceeds max records", code="E_EVIDENCE_LIMIT")
    return "test_coverage_observed", "", {}, records


def _parse_service_deps(
    data: Any,
    diagnostics: list[str],
) -> tuple[str, str, dict[str, str], list[EvidenceRecord]]:
    git_sha = ""
    if isinstance(data, dict):
        git_sha = sanitize(str(data.get("git_sha") or data.get("commit") or ""), 64)
        items = data.get("dependencies") if "dependencies" in data else data.get("edges")
    else:
        items = data
    if not isinstance(items, list):
        raise EvidenceError("service-deps must be a list or contain 'dependencies'/'edges'",
                            code="E_EVIDENCE_SCHEMA")
    if len(items) > MAX_EVIDENCE_RECORDS:
        raise EvidenceError("service-deps exceeds max records", code="E_EVIDENCE_LIMIT")
    records: list[EvidenceRecord] = []
    for item in items:
        if not isinstance(item, dict):
            raise EvidenceError("service-deps item must be an object", code="E_EVIDENCE_SCHEMA")
        src = sanitize(redact_secrets(str(item.get("caller") or item.get("src") or item.get("source") or "")), 120)
        dst = sanitize(redact_secrets(str(item.get("callee") or item.get("dst") or item.get("target") or "")), 120)
        endpoint = sanitize(redact_secrets(str(item.get("endpoint") or "")), 200)
        if not src or not (dst or endpoint):
            diagnostics.append("skipped incomplete service-deps record missing caller or callee")
            continue
        records.append(
            EvidenceRecord(
                kind="endpoint_call" if endpoint else "service_dep",
                src=src,
                dst=endpoint or dst,
                service=src,
                target_service=dst,
                endpoint=endpoint,
                protocol=sanitize(str(item.get("protocol") or ""), 40),
                count=max(1, _as_int(item.get("count"), field="count", default=1)),
                attributes=_sanitize_attributes(item.get("attributes")),
            )
        )
    return "runtime_observed", git_sha, {}, records


def parse_evidence_text(
    text: str,
    repo_root: str,
    *,
    fmt: str = "auto",
    source_path: str = "",
    git_sha: str | None = None,
    label: str | None = None,
    source_id: str | None = None,
) -> EvidenceBundle:
    """Validate and parse evidence text into a normalized ``EvidenceBundle``."""
    if fmt not in VALID_EVIDENCE_FORMATS:
        raise EvidenceError(
            f"unsupported evidence format {fmt!r}",
            code="E_EVIDENCE_FORMAT",
            hint=f"choose one of: {', '.join(VALID_EVIDENCE_FORMATS)}",
        )
    raw_bytes = len(text.encode("utf-8", errors="replace"))
    if raw_bytes > MAX_EVIDENCE_FILE_BYTES:
        raise EvidenceError(
            f"evidence file exceeds maximum size ({MAX_EVIDENCE_FILE_BYTES} bytes)",
            code="E_EVIDENCE_SIZE",
        )

    parsed_json: Any = None
    if fmt != "lcov":
        try:
            parsed_json = json.loads(text)
        except json.JSONDecodeError as exc:
            if fmt != "auto":
                raise EvidenceError(
                    f"invalid JSON in evidence file (line {exc.lineno})",
                    code="E_EVIDENCE_JSON",
                ) from exc
        if parsed_json is not None:
            _check_json_depth(parsed_json)

    resolved_fmt = _detect_format(text, parsed_json) if fmt == "auto" else fmt
    diagnostics: list[str] = []
    if resolved_fmt == "native":
        source_kind, parsed_sha, file_hashes, records = _parse_native(parsed_json, repo_root, diagnostics)
    elif resolved_fmt == "otel":
        source_kind, parsed_sha, file_hashes, records = _parse_otel(parsed_json, repo_root, diagnostics)
    elif resolved_fmt == "coverage-json":
        source_kind, parsed_sha, file_hashes, records = _parse_coverage_json(parsed_json, repo_root, diagnostics)
    elif resolved_fmt == "lcov":
        source_kind, parsed_sha, file_hashes, records = _parse_lcov(text, repo_root, diagnostics)
    elif resolved_fmt == "istanbul":
        source_kind, parsed_sha, file_hashes, records = _parse_istanbul(parsed_json, repo_root, diagnostics)
    elif resolved_fmt == "service-deps":
        source_kind, parsed_sha, file_hashes, records = _parse_service_deps(parsed_json, diagnostics)
    else:  # pragma: no cover
        raise EvidenceError(f"unsupported evidence format {resolved_fmt!r}")

    final_sha = sanitize(git_sha.strip(), 64) if git_sha else parsed_sha
    clean_source = to_posix(os.path.basename(source_path)) if source_path else ""
    clean_label = sanitize(label or clean_source or resolved_fmt, 120)
    rec_digest = stable_digest(
        [resolved_fmt, source_kind, final_sha, json.dumps([r.to_dict() for r in records], sort_keys=True)]
    )[:12]
    ev_id = sanitize(source_id, 64) if source_id else f"ev-{rec_digest}"
    return EvidenceBundle(
        evidence_id=ev_id,
        schema_version=EVIDENCE_SCHEMA_VERSION,
        format=resolved_fmt,
        source_kind=source_kind,
        label=clean_label,
        source_path=clean_source,
        git_sha=final_sha,
        file_hashes=file_hashes,
        records=records,
        diagnostics=diagnostics[:100],
    )


def classify_bundle(
    bundle: EvidenceBundle,
    *,
    snapshot: Snapshot | None = None,
    head_sha: str | None = None,
    known_services: set[str] | None = None,
) -> dict[str, Any]:
    """Classify an evidence bundle's compatibility with the current snapshot."""
    reasons: list[str] = []
    if bundle.schema_version != EVIDENCE_SCHEMA_VERSION:
        return {
            "evidence_id": bundle.evidence_id,
            "compatibility": COMPAT_REJECTED,
            "authoritative": False,
            "reasons": [f"unsupported schema_version={bundle.schema_version}"],
            "matched_files": [],
            "mismatched_files": [],
            "unmapped_files": [],
        }

    if bundle.git_sha and head_sha:
        a = bundle.git_sha.lower()
        b = head_sha.lower()
        if not (b.startswith(a) or a.startswith(b)):
            return {
                "evidence_id": bundle.evidence_id,
                "compatibility": COMPAT_STALE,
                "authoritative": COMPAT_STALE in AUTHORITATIVE_COMPAT,
                "reasons": [f"evidence git_sha {a[:12]} differs from HEAD {b[:12]}"],
                "matched_files": [],
                "mismatched_files": [],
                "unmapped_files": [],
            }
        reasons.append(f"git_sha {a[:12]} matches HEAD")

    matched_files: list[str] = []
    mismatched_files: list[str] = []
    unmapped_files: list[str] = []
    snap_entries = {e.rel_path: e for e in snapshot.analysed()} if snapshot is not None else {}

    for path, expected_hash in sorted(bundle.file_hashes.items()):
        entry = snap_entries.get(path)
        if entry is None:
            unmapped_files.append(path)
        elif entry.content_hash and entry.content_hash != expected_hash:
            mismatched_files.append(path)
        else:
            matched_files.append(path)

    if mismatched_files:
        return {
            "evidence_id": bundle.evidence_id,
            "compatibility": COMPAT_STALE,
            "authoritative": False,
            "reasons": [
                f"content hash mismatch on {len(mismatched_files)} file(s): "
                + ", ".join(mismatched_files[:5])
            ],
            "matched_files": matched_files,
            "mismatched_files": mismatched_files,
            "unmapped_files": unmapped_files,
        }

    referenced_files = sorted(
        {r.file for r in bundle.records if r.file} | {r.test_file for r in bundle.records if r.test_file}
    )
    mapped_records = 0
    unmapped_records = 0
    services_set = known_services or set()
    for rec in bundle.records:
        file_ok = bool(rec.file and (not snap_entries or rec.file in snap_entries))
        svc_ok = bool(
            (rec.service and rec.service in services_set)
            or (rec.target_service and rec.target_service in services_set)
        )
        sym_hint = bool(rec.dst or rec.src or rec.endpoint)
        if file_ok or svc_ok or (bundle.git_sha and head_sha and sym_hint):
            mapped_records += 1
        else:
            unmapped_records += 1

    if snapshot is not None:
        for rf in referenced_files:
            if rf in snap_entries and rf not in matched_files:
                matched_files.append(rf)
            elif rf not in snap_entries and rf not in unmapped_files:
                unmapped_files.append(rf)

    if bundle.diagnostics:
        unmapped_records += len(bundle.diagnostics)

    if not bundle.records:
        compat = COMPAT_UNVERIFIED
        reasons.append("bundle contains zero usable records")
    elif unmapped_files or unmapped_records:
        if matched_files or mapped_records:
            compat = COMPAT_PARTIAL
            reasons.append(
                f"{mapped_records} mapped, {len(unmapped_files)} unmapped file(s)"
            )
        else:
            compat = COMPAT_UNVERIFIED
            reasons.append("no records mapped to snapshot files or services")
    elif (bundle.git_sha and head_sha) or matched_files or (mapped_records and not services_set):
        if bundle.git_sha and head_sha:
            compat = COMPAT_MATCHED
        elif bundle.file_hashes and not unmapped_files:
            compat = COMPAT_MATCHED
        elif matched_files:
            compat = COMPAT_PARTIAL
            reasons.append("mapped by path without commit SHA verification")
        else:
            compat = COMPAT_PARTIAL
            reasons.append("mapped by symbol/service name without commit SHA verification")
    else:
        compat = COMPAT_UNVERIFIED
        reasons.append("no commit SHA, file hashes, or mapped snapshot paths")

    return {
        "evidence_id": bundle.evidence_id,
        "compatibility": compat,
        "authoritative": compat in AUTHORITATIVE_COMPAT,
        "reasons": reasons,
        "matched_files": sorted(set(matched_files)),
        "mismatched_files": sorted(set(mismatched_files)),
        "unmapped_files": sorted(set(unmapped_files)),
    }


def load_evidence_store(root: str) -> list[EvidenceBundle]:
    path = evidence_path(root)
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise EvidenceError(f"cannot read evidence store {path}: {exc}", code="E_EVIDENCE_STORE") from exc
    if not isinstance(data, dict) or data.get("schema_version") != EVIDENCE_SCHEMA_VERSION:
        raise EvidenceError("invalid evidence store schema", code="E_EVIDENCE_STORE")
    bundles = [EvidenceBundle.from_dict(item) for item in (data.get("artifacts") or [])]
    return sorted(bundles, key=lambda b: b.evidence_id)


def save_evidence_store(root: str, bundles: list[EvidenceBundle]) -> str:
    directory = os.path.join(os.path.abspath(root), CONFIG_DIR)
    os.makedirs(directory, exist_ok=True)
    path = evidence_path(root)
    ordered = sorted(bundles, key=lambda b: b.evidence_id)
    payload = {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "artifacts": [b.to_dict() for b in ordered],
    }
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return path


def import_evidence(
    root: str,
    file_path: str,
    *,
    fmt: str = "auto",
    git_sha: str | None = None,
    label: str | None = None,
    source_id: str | None = None,
    persist: bool = True,
) -> EvidenceBundle:
    """Read, validate, parse, and optionally persist an evidence artifact."""
    abs_file = os.path.abspath(file_path)
    if not os.path.exists(abs_file):
        raise EvidenceError(f"evidence file not found: {file_path}", code="E_EVIDENCE_NOT_FOUND")
    size = os.path.getsize(abs_file)
    if size > MAX_EVIDENCE_FILE_BYTES:
        raise EvidenceError(
            f"evidence file exceeds maximum size ({size} > {MAX_EVIDENCE_FILE_BYTES} bytes)",
            code="E_EVIDENCE_SIZE",
        )
    try:
        with open(abs_file, "r", encoding="utf-8-sig") as handle:
            text = handle.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise EvidenceError(f"cannot read evidence file {file_path}: {exc}", code="E_EVIDENCE_READ") from exc

    bundle = parse_evidence_text(
        text,
        root,
        fmt=fmt,
        source_path=file_path,
        git_sha=git_sha,
        label=label,
        source_id=source_id,
    )
    if persist:
        existing = [b for b in load_evidence_store(root) if b.evidence_id != bundle.evidence_id]
        existing.append(bundle)
        save_evidence_store(root, existing)
    return bundle


def clear_evidence(root: str) -> bool:
    path = evidence_path(root)
    if not os.path.exists(path):
        return False
    os.remove(path)
    return True

