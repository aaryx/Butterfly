"""Isolated TypeScript & JavaScript semantic adapter (Compiler API backend).

Security & isolation invariants
-------------------------------
* Repository source code is NEVER executed, required, or imported.
* The Node worker (`butterfly/_ts_extractor.cjs`) creates an in-memory
  ``ts.CompilerHost`` serving only the snapshot's file dictionary plus
  TypeScript's built-in ``lib.*.d.ts`` declarations.
* If Node.js or the isolated ``typescript`` backend is unavailable, ``probe()``
  and ``extract_batch()`` degrade explicitly to ``unavailable`` /
  ``unsupported_backend`` so analysis becomes ``PARTIAL``, never silent.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from . import ADAPTER_VERSION
from .adapters import (
    AdapterAvailability,
    AdapterCapability,
    IRCall,
    IRExport,
    IRImport,
    IRModule,
    IRReference,
    IRSymbol,
    IRTypeRef,
    IRUnresolved,
)
from .pyextract import FileFacts

TS_EXTENSIONS = (".ts", ".tsx", ".mts", ".cts")
JS_EXTENSIONS = (".js", ".jsx", ".mjs", ".cjs")
TS_JS_EXTENSIONS = TS_EXTENSIONS + JS_EXTENSIONS

DEFAULT_BUDGETS = {
    "max_file_bytes": 1_048_576,
    "timeout_ms": 15_000,
    "max_output_bytes": 8_388_608,
    "max_batch_targets": 120,
}


def ts_module_name_for(rel_path: str) -> tuple[str, bool]:
    """Derive canonical module qualname for a TS/JS repository-relative path."""
    norm = rel_path.replace("\\", "/")
    for ext in TS_JS_EXTENSIONS:
        if norm.lower().endswith(ext):
            norm = norm[: -len(ext)]
            break
    parts = [p for p in norm.split("/") if p]
    is_pkg = bool(parts and parts[-1] == "index")
    if is_pkg and len(parts) > 1:
        parts = parts[:-1]
    return ".".join(parts), is_pkg


def is_ts_test_path(rel_path: str) -> bool:
    lower = rel_path.lower().replace("\\", "/")
    name = lower.rsplit("/", 1)[-1]
    if any(
        name.endswith(s)
        for s in (
            ".test.ts", ".test.tsx", ".test.js", ".test.jsx",
            ".spec.ts", ".spec.tsx", ".spec.js", ".spec.jsx",
        )
    ):
        return True
    segs = lower.split("/")[:-1]
    return any(s in ("tests", "test", "__tests__") for s in segs)


def _strip_jsonc(text: str) -> str:
    """Strip // line comments and /* */ block comments safely outside string literals."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_str = False
    escape = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] not in ("\r", "\n"):
                i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
        else:
            out.append(ch)
            i += 1
    # Remove trailing commas before } or ] cleanly
    cleaned = re.sub(r",(\s*[}\]])", r"\1", "".join(out))
    return cleaned


def _parse_tsconfig_from_snapshot(snapshot: Any) -> dict[str, Any]:
    raw_bytes = snapshot.files.get("tsconfig.json")
    if not raw_bytes:
        return {}
    try:
        data = json.loads(_strip_jsonc(raw_bytes.decode("utf-8", errors="replace")))
    except (json.JSONDecodeError, TypeError, ValueError):
        return {}
    opts = data.get("compilerOptions") if isinstance(data, dict) else None
    if not isinstance(opts, dict):
        return {}
    out: dict[str, Any] = {}
    if isinstance(opts.get("baseUrl"), str) and ".." not in opts["baseUrl"]:
        out["baseUrl"] = opts["baseUrl"]
    if isinstance(opts.get("paths"), dict):
        safe_paths = {}
        for k, v in opts["paths"].items():
            if isinstance(k, str) and isinstance(v, list):
                safe_vals = [x for x in v if isinstance(x, str) and ".." not in x]
                if safe_vals:
                    safe_paths[k] = safe_vals
        if safe_paths:
            out["paths"] = safe_paths
    return out


def _worker_path() -> Path:
    return Path(__file__).resolve().parent / "_ts_extractor.cjs"


def _find_typescript_package() -> Path | None:
    root = Path(__file__).resolve().parent.parent
    candidates = [
        Path.cwd() / ".butterfly-backends" / "ts" / "node_modules" / "typescript" / "package.json",
        Path.home() / ".butterfly" / "backends" / "ts" / "node_modules" / "typescript" / "package.json",
        root / ".butterfly-backends" / "ts" / "node_modules" / "typescript" / "package.json",
        Path(__file__).resolve().parent / "node_modules" / "typescript" / "package.json",
    ]
    env_dir = os.environ.get("BUTTERFLY_TS_BACKEND", "").strip()
    if env_dir:
        candidates.insert(0, Path(env_dir) / "node_modules" / "typescript" / "package.json")
        candidates.insert(0, Path(env_dir) / "package.json")
    for cand in candidates:
        if cand.is_file():
            try:
                meta = json.loads(cand.read_text(encoding="utf-8"))
                # Require TypeScript Compiler API (v4/v5 JS API; TS 7+ removed synchronous createProgram)
                ver = str(meta.get("version", ""))
                major = int(ver.split(".", 1)[0]) if ver and ver[0].isdigit() else 0
                if 4 <= major < 7:
                    return cand.parent
            except (OSError, ValueError, json.JSONDecodeError):
                continue
    return None


def probe_ts_backend(language: str = "typescript") -> AdapterAvailability:
    node_bin = shutil.which("node")
    if not node_bin:
        return AdapterAvailability(
            language=language,
            available=False,
            status="unavailable",
            reason="node runtime not found on PATH",
            missing_dependencies=("node",),
        )
    ts_pkg = _find_typescript_package()
    if ts_pkg is None:
        return AdapterAvailability(
            language=language,
            available=False,
            status="unavailable",
            reason="isolated TypeScript Compiler API package (v4/v5) not installed",
            missing_dependencies=("typescript",),
        )
    if not _worker_path().is_file():
        return AdapterAvailability(
            language=language,
            available=False,
            status="unavailable",
            reason="TypeScript extractor worker script missing",
            missing_dependencies=("_ts_extractor.cjs",),
        )
    try:
        meta = json.loads((ts_pkg / "package.json").read_text(encoding="utf-8"))
        version = str(meta.get("version", "unknown"))
    except (OSError, json.JSONDecodeError):
        version = "unknown"
    return AdapterAvailability(
        language=language,
        available=True,
        status="ready",
        backend_version=f"ts-{version}",
        reason=f"isolated Node+TypeScript backend ({ts_pkg})",
    )


class TypeScriptAdapter:
    """Adapter for TypeScript (.ts, .tsx, .mts, .cts) via non-executing Compiler API."""

    capability = AdapterCapability(
        language="typescript",
        adapter_name="butterfly.typescript",
        adapter_version=ADAPTER_VERSION,
        supported_versions=("ES2020", "ES2022", "TS5"),
        extensions=TS_EXTENSIONS,
        parser="typescript.compiler_api",
        semantic_backend="node-ts-host-isolated",
        supported_relations=(
            "defines",
            "imports",
            "calls",
            "references",
            "inherits",
            "consumes_api",
            "publishes",
            "subscribes",
            "configures",
            "tests",
        ),
        limitations=(
            "runs via isolated non-executing TypeScript Compiler API subprocess",
            "dynamic import(expr), require(var), eval, Function, Proxy, and bracket calls stay unresolved",
            "repository plugins and build scripts are never loaded or executed",
        ),
        required_dependencies=("node", "typescript"),
        resource_budgets=dict(DEFAULT_BUDGETS),
        cache_schema_version="1",
        optional_backend=True,
    )

    def probe(self) -> AdapterAvailability:
        return probe_ts_backend("typescript")

    def extract_file(
        self,
        rel_path: str,
        module: str,
        text: str,
        content_hash: str,
        *,
        is_package: bool = False,
    ) -> IRModule:
        res = extract_ts_js_batch(
            [(rel_path, module, "typescript", text, content_hash, is_package)],
            context_files={rel_path: text},
        )
        return res[0]


class JavaScriptAdapter:
    """Adapter for JavaScript (.js, .jsx, .mjs, .cjs) via non-executing Compiler API."""

    capability = AdapterCapability(
        language="javascript",
        adapter_name="butterfly.javascript",
        adapter_version=ADAPTER_VERSION,
        supported_versions=("ES2020", "ES2022", "CommonJS", "ESM"),
        extensions=JS_EXTENSIONS,
        parser="typescript.compiler_api.allowJs",
        semantic_backend="node-ts-host-isolated",
        supported_relations=(
            "defines",
            "imports",
            "calls",
            "references",
            "inherits",
            "consumes_api",
            "publishes",
            "subscribes",
            "configures",
            "tests",
        ),
        limitations=(
            "runs via isolated non-executing TypeScript Compiler API (allowJs)",
            "dynamic import(expr), require(var), eval, Function, Proxy, and bracket calls stay unresolved",
            "repository plugins and build scripts are never loaded or executed",
        ),
        required_dependencies=("node", "typescript"),
        resource_budgets=dict(DEFAULT_BUDGETS),
        cache_schema_version="1",
        optional_backend=True,
    )

    def probe(self) -> AdapterAvailability:
        return probe_ts_backend("javascript")

    def extract_file(
        self,
        rel_path: str,
        module: str,
        text: str,
        content_hash: str,
        *,
        is_package: bool = False,
    ) -> IRModule:
        res = extract_ts_js_batch(
            [(rel_path, module, "javascript", text, content_hash, is_package)],
            context_files={rel_path: text},
        )
        return res[0]


def extract_ts_js_batch(
    targets: list[tuple[str, str, str, str, str, bool]],
    *,
    context_files: dict[str, str] | None = None,
    tsconfig: dict[str, Any] | None = None,
    timeout_s: float = 15.0,
    max_output_bytes: int = DEFAULT_BUDGETS["max_output_bytes"],
) -> list[IRModule]:
    """Extract IRModules for TS/JS targets via bounded non-executing subprocess.

    Each target tuple is ``(rel_path, module_name, language, text, content_hash, is_package)``.
    """
    if not targets:
        return []

    avail = probe_ts_backend(targets[0][2])
    if not avail.available:
        out: list[IRModule] = []
        for rel_path, module, lang, _txt, chash, is_pkg in targets:
            out.append(
                IRModule(
                    path=rel_path,
                    module=module,
                    language=lang,
                    status="unsupported_backend",
                    content_hash=chash,
                    error=avail.reason,
                    is_package=is_pkg,
                    is_test_file=is_ts_test_path(rel_path),
                    diagnostics=[f"TS_BACKEND_UNAVAILABLE: {avail.reason}"],
                    unresolved=[
                        IRUnresolved(
                            path=rel_path,
                            line=0,
                            expression=rel_path,
                            category="unsupported_backend",
                            reason=avail.reason,
                            enclosing=module,
                            blocking=True,
                        )
                    ],
                )
            )
        return out

    files_map = dict(context_files or {})
    batch_limit = DEFAULT_BUDGETS["max_batch_targets"]
    if len(targets) > batch_limit:
        combined: list[IRModule] = []
        for start in range(0, len(targets), batch_limit):
            combined.extend(
                extract_ts_js_batch(
                    targets[start : start + batch_limit],
                    context_files=files_map,
                    tsconfig=tsconfig,
                    timeout_s=timeout_s,
                    max_output_bytes=max_output_bytes,
                )
            )
        return combined

    target_specs = []
    for rel_path, module, lang, text, chash, _is_pkg in targets:
        files_map.setdefault(rel_path, text)
        target_specs.append({
            "path": rel_path,
            "module": module,
            "language": lang,
            "isTest": is_ts_test_path(rel_path),
            "contentHash": chash,
        })

    payload = {
        "files": files_map,
        "targets": target_specs,
        "tsconfig": tsconfig or {},
        "maxOutputBytes": max_output_bytes,
    }
    node_bin = shutil.which("node") or "node"
    ts_pkg = _find_typescript_package()
    env = dict(os.environ)
    if ts_pkg is not None:
        env["BUTTERFLY_TS_PACKAGE_DIR"] = str(ts_pkg)
    try:
        proc = subprocess.run(
            [node_bin, str(_worker_path())],
            input=json.dumps(payload),
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=timeout_s,
            env=env,
            shell=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return [
            IRModule(
                path=rel_path,
                module=module,
                language=lang,
                status="parse_error",
                content_hash=chash,
                error=f"TypeScript backend execution failed: {exc}",
                is_package=is_pkg,
                is_test_file=is_ts_test_path(rel_path),
                diagnostics=[f"TS_BACKEND_ERROR: {exc}"],
            )
            for rel_path, module, lang, _txt, chash, is_pkg in targets
        ]

    if proc.returncode != 0 or not proc.stdout:
        detail = (proc.stderr or "").strip()[:240] or f"exit={proc.returncode}"
        if proc.returncode == 2 and len(targets) > 1:
            mid = len(targets) // 2
            return extract_ts_js_batch(
                targets[:mid],
                context_files=files_map,
                tsconfig=tsconfig,
                timeout_s=timeout_s,
                max_output_bytes=max_output_bytes,
            ) + extract_ts_js_batch(
                targets[mid:],
                context_files=files_map,
                tsconfig=tsconfig,
                timeout_s=timeout_s,
                max_output_bytes=max_output_bytes,
            )
        return [
            IRModule(
                path=rel_path,
                module=module,
                language=lang,
                status="parse_error",
                content_hash=chash,
                error=f"TypeScript backend failed: {detail}",
                is_package=is_pkg,
                is_test_file=is_ts_test_path(rel_path),
                diagnostics=[f"TS_BACKEND_ERROR: {detail}"],
            )
            for rel_path, module, lang, _txt, chash, is_pkg in targets
        ]

    try:
        decoded = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return [
            IRModule(
                path=rel_path,
                module=module,
                language=lang,
                status="parse_error",
                content_hash=chash,
                error=f"Invalid JSON from TypeScript backend: {exc}",
                is_package=is_pkg,
                is_test_file=is_ts_test_path(rel_path),
            )
            for rel_path, module, lang, _txt, chash, is_pkg in targets
        ]

    # Map file path -> canonical module name so relative/tsconfig resolved imports convert seamlessly
    path_to_mod = {rel_path: module for rel_path, module, *_ in targets}
    for rel_path in files_map:
        if rel_path not in path_to_mod:
            path_to_mod[rel_path] = ts_module_name_for(rel_path)[0]

    modules_out: list[IRModule] = []
    for raw in decoded.get("modules", []):
        rel_path = raw.get("path", "")
        mod_name = raw.get("module", "")
        lang = raw.get("language", "typescript")
        ir_imports = []
        for imp in raw.get("imports", []):
            rm = imp.get("resolved_module")
            if rm and rm in path_to_mod:
                resolved_mod = path_to_mod[rm]
                lvl = 0
            else:
                resolved_mod = imp.get("source")
                lvl = int(imp.get("level", 0))
            ir_imports.append(
                IRImport(
                    source=imp.get("source", ""),
                    resolved_module=resolved_mod,
                    level=lvl,
                    names=[list(pair) for pair in imp.get("names", [])],
                    lineno=int(imp.get("lineno", 0)),
                    local=bool(imp.get("local", False)),
                    import_kind=imp.get("import_kind", "es_import"),
                )
            )
        ir_exports = [
            IRExport(
                name=e.get("name", ""),
                target=e.get("target", ""),
                source=path_to_mod.get(e.get("source") or "", e.get("source")),
                lineno=int(e.get("lineno", 0)),
                is_default=bool(e.get("is_default", False)),
                is_reexport=bool(e.get("is_reexport", False)),
            )
            for e in raw.get("exports", [])
        ]
        is_test_file = bool(raw.get("is_test_file", False))
        ir_symbols = [
            IRSymbol(
                qualname=s.get("qualname", ""),
                name=s.get("name", ""),
                kind=(
                    "test"
                    if is_test_file
                    and s.get("kind", "function") == "function"
                    and str(s.get("name", "")).lower().startswith("test")
                    else s.get("kind", "function")
                ),
                language=lang,
                lineno=int(s.get("lineno", 0)),
                end_lineno=int(s.get("end_lineno", 0)),
                parent=s.get("parent"),
                enclosing_class=s.get("enclosing_class"),
                is_async=bool(s.get("is_async", False)),
                exported=bool(s.get("exported", True)),
                decorators=list(s.get("decorators") or []),
                params=list(s.get("params") or []),
                returns=s.get("returns"),
                hashes=dict(s.get("hashes") or {}),
                docstring_hash=s.get("docstring_hash"),
                bases=list(s.get("bases") or []),
                members=list(s.get("members") or []),
            )
            for s in raw.get("symbols", [])
        ]
        ir_calls = [
            IRCall(
                enclosing=c.get("enclosing", mod_name),
                enclosing_class=c.get("enclosing_class"),
                parts=list(c.get("parts") or []),
                lineno=int(c.get("lineno", 0)),
                local_names=list(c.get("local_names") or []),
                positional_strings=list(c.get("positional_strings") or []),
                n_args=int(c.get("n_args", 0)),
                keywords=list(c.get("keywords") or []),
                outer_locals=list(c.get("outer_locals") or []),
                receiver_call=list(c.get("receiver_call") or []),
                conditional_targets=list(c.get("conditional_targets") or []),
                kw_strings=dict(c.get("kw_strings") or {}),
                http_hint=dict(c.get("http_hint") or {}),
                resolved_target=dict(c.get("resolved_target") or {}),
            )
            for c in raw.get("calls", [])
        ]
        ir_unres = [
            IRUnresolved(
                path=u.get("path", rel_path),
                line=int(u.get("line", 0)),
                expression=u.get("expression", ""),
                category=u.get("category", "unknown"),
                reason=u.get("reason", ""),
                enclosing=u.get("enclosing", mod_name),
                candidates=list(u.get("candidates") or []),
                blocking=bool(u.get("blocking", True)),
            )
            for u in raw.get("unresolved", [])
        ]
        ir_type_refs = [
            IRTypeRef(
                enclosing=t.get("enclosing", mod_name),
                symbol=t.get("symbol", mod_name),
                type_name=t.get("type_name", ""),
                lineno=int(t.get("lineno", 0)),
                role=t.get("role", "reference"),
            )
            for t in raw.get("type_refs", [])
        ]
        ir_refs = [
            IRReference(
                enclosing=r.get("enclosing", mod_name),
                enclosing_class=r.get("enclosing_class"),
                parts=list(r.get("parts") or []),
                lineno=int(r.get("lineno", 0)),
                local_names=list(r.get("local_names") or []),
                outer_locals=list(r.get("outer_locals") or []),
            )
            for r in raw.get("references", [])
        ]
        modules_out.append(
            IRModule(
                path=rel_path,
                module=mod_name,
                language=lang,
                status=raw.get("status", "ok"),
                content_hash=raw.get("content_hash", ""),
                error=raw.get("error"),
                is_package=bool(raw.get("is_package", False)),
                is_test_file=bool(raw.get("is_test_file", False)),
                symbols=ir_symbols,
                imports=ir_imports,
                exports=ir_exports,
                calls=ir_calls,
                type_refs=ir_type_refs,
                references=ir_refs,
                decorators=list(raw.get("decorators") or []),
                sql=list(raw.get("sql") or []),
                env_reads=list(raw.get("env_reads") or []),
                config_declarations=list(raw.get("config_declarations") or []),
                unresolved=ir_unres,
                module_hash=raw.get("module_hash", ""),
                diagnostics=list(raw.get("diagnostics") or []),
                all_exports=list(raw.get("all_exports") or []),
                scope_bindings=dict(raw.get("scope_bindings") or {}),
                class_attributes=dict(raw.get("class_attributes") or {}),
                router_prefixes=dict(raw.get("router_prefixes") or {}),
                event_namespaces=dict(raw.get("event_namespaces") or {}),
            )
        )
    return modules_out

