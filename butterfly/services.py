"""Service-scoped identity resolution for polyglot and multi-service repositories.

Prevents silent endpoint/event collisions when distinct services define identical
routes (e.g. ``GET /users`` in both ``orders`` and ``billing``). Unscoped
single-service repositories preserve canonical ``METHOD /path`` keys.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from .config import CONFIG_DIR
from .errors import ConfigError

SERVICES_FILE = "services.json"


@dataclass(frozen=True)
class ServiceSpec:
    """Explicit or layout-derived service boundary."""

    name: str
    roots: tuple[str, ...] = ()
    base_urls: tuple[str, ...] = ()
    namespaces: tuple[str, ...] = ()
    api_version: str = ""


def parse_services_manifest(raw: Any) -> list[ServiceSpec]:
    if not isinstance(raw, dict):
        raise ConfigError(".butterfly/services.json root must be an object")
    items = raw.get("services")
    if not isinstance(items, list):
        raise ConfigError(".butterfly/services.json must define a 'services' array")
    specs: list[ServiceSpec] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"].strip():
            raise ConfigError("every service entry must specify a non-empty string 'name'")
        name = item["name"].strip()
        if name in seen:
            raise ConfigError(f"duplicate service name in services.json: {name}")
        seen.add(name)
        roots = tuple(str(r).replace("\\", "/").strip("/") for r in (item.get("roots") or []) if str(r).strip())
        base_urls = tuple(str(u).rstrip("/") for u in (item.get("base_urls") or []) if str(u).strip())
        namespaces = tuple(str(ns).strip() for ns in (item.get("namespaces") or []) if str(ns).strip())
        api_version = str(item.get("api_version") or "").strip()
        specs.append(
            ServiceSpec(
                name=name,
                roots=roots,
                base_urls=base_urls,
                namespaces=namespaces,
                api_version=api_version,
            )
        )
    return specs


def discover_services(snapshot: Any) -> list[ServiceSpec]:
    """Load service specs from ``.butterfly/services.json`` or distinct ``services/<name>/`` roots."""
    manifest_rel = f"{CONFIG_DIR}/{SERVICES_FILE}"
    raw_bytes = snapshot.files.get(manifest_rel)
    if raw_bytes is not None:
        try:
            data = json.loads(raw_bytes.decode("utf-8-sig"))
        except (json.JSONDecodeError, ValueError) as exc:
            raise ConfigError(f"invalid {manifest_rel}: {exc}") from exc
        return parse_services_manifest(data)

    # Infer multi-service roots ONLY when >= 2 distinct top-level services/apps subdirs exist.
    found: dict[str, set[str]] = {}
    for entry in snapshot.analysed():
        parts = entry.rel_path.replace("\\", "/").split("/")
        if len(parts) >= 3 and parts[0] in ("services", "apps"):
            svc = parts[1]
            prefix = f"{parts[0]}/{svc}"
            found.setdefault(svc, set()).add(prefix)
    if len(found) < 2:
        return []
    return [
        ServiceSpec(name=svc, roots=tuple(sorted(roots)))
        for svc, roots in sorted(found.items())
    ]


def service_for_path(rel_path: str, services: list[ServiceSpec]) -> ServiceSpec | None:
    norm = rel_path.replace("\\", "/").lstrip("./")
    best: tuple[int, ServiceSpec] | None = None
    for spec in services:
        for root in spec.roots:
            if norm == root or norm.startswith(root + "/"):
                if best is None or len(root) > best[0]:
                    best = (len(root), spec)
    return best[1] if best else None


def scoped_endpoint_qualname(
    method: str,
    path: str,
    *,
    service: str = "",
    api_version: str = "",
) -> str:
    clean_path = "/" + path.lstrip("/") if path else "/"
    if len(clean_path) > 1:
        clean_path = clean_path.rstrip("/") or "/"
    base = f"{method.upper()} {clean_path}"
    if service and api_version:
        return f"{service}@{api_version}::{base}"
    if service:
        return f"{service}::{base}"
    return base


def match_target_service_from_url(
    url: str,
    services: list[ServiceSpec],
) -> tuple[str, str]:
    """Extract optional ``(service_name, stripped_path)`` from explicit URL host or base_url prefix."""
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    raw_path = parsed.path if "://" in url else url.split("?")[0]
    norm_path = ("/" + raw_path.lstrip("/")).rstrip("/") or "/"

    for spec in services:
        if host and (host == spec.name.lower() or host.startswith(spec.name.lower() + ".")):
            return spec.name, norm_path
        for base in spec.base_urls:
            base_path = urlsplit(base).path if "://" in base else base
            base_clean = ("/" + base_path.lstrip("/")).rstrip("/")
            if "://" in base:
                base_host = (urlsplit(base).hostname or "").lower()
                if base_host and base_host == host and norm_path.startswith(base_clean):
                    suffix = norm_path[len(base_clean):] or "/"
                    return spec.name, ("/" + suffix.lstrip("/")).rstrip("/") or "/"
            elif base_clean and (norm_path == base_clean or norm_path.startswith(base_clean + "/")):
                suffix = norm_path[len(base_clean):] or "/"
                return spec.name, ("/" + suffix.lstrip("/")).rstrip("/") or "/"
    return "", norm_path


def load_services_file(root: str) -> list[ServiceSpec]:
    path = os.path.join(root, CONFIG_DIR, SERVICES_FILE)
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8-sig") as handle:
        data = json.load(handle)
    return parse_services_manifest(data)

