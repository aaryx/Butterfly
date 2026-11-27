"""Persistent, disposable analysis cache.

Only per-file *facts* are cached; whole-repository resolution is always recomputed.
That is a deliberate design decision: resolution depends on global state
(imports, symbol tables), so caching it would make incremental correctness a
research problem. Caching facts keeps incremental runs cheap while making
"incremental == full rebuild" a structural guarantee for graph output.

The cache is never a source of truth. Deleting it changes nothing but speed.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from dataclasses import asdict
from typing import Any

from . import ADAPTER_VERSION
from .config import CACHE_FILE, CONFIG_DIR
from .errors import CacheError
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

SCHEMA_VERSION = 1


def cache_path(root: str) -> str:
    return os.path.join(root, CONFIG_DIR, CACHE_FILE)


class FactCache:
    """Content-addressed per-file fact cache."""

    def __init__(self, root: str, *, config_fingerprint: str) -> None:
        self.path = cache_path(root)
        self.root = os.path.abspath(root)
        self.fingerprint = config_fingerprint
        self.diagnostics: list[dict[str, Any]] = []
        self.hits = 0
        self.misses = 0
        self._in_batch = False
        self._connection: sqlite3.Connection | None = None
        self._open()

    # -- lifecycle ------------------------------------------------------
    def _open(self) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        # Keep the tool's own artifacts out of the user's Git status.
        ignore = os.path.join(os.path.dirname(self.path), ".gitignore")
        if not os.path.exists(ignore):
            try:
                with open(ignore, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write("*\n")
            except OSError:
                pass
        try:
            self._connection = sqlite3.connect(self.path, timeout=10.0)
            self._connection.execute("PRAGMA journal_mode=WAL")
            self._connection.execute("PRAGMA synchronous=NORMAL")
            self._connection.execute(
                "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            self._connection.execute(
                "CREATE TABLE IF NOT EXISTS file_facts ("
                "path TEXT PRIMARY KEY, content_hash TEXT NOT NULL, "
                "adapter_version TEXT NOT NULL, facts TEXT NOT NULL)")
            self._connection.commit()
            self._verify_meta()
        except sqlite3.DatabaseError as exc:
            self._recover(exc)

    def _recover(self, exc: Exception) -> None:
        """A corrupt cache is discarded, never trusted or repaired in place."""
        try:
            if self._connection is not None:
                self._connection.close()
        except sqlite3.Error:  # pragma: no cover - defensive
            pass
        quarantine = f"{self.path}.corrupt-{int(time.time())}"
        try:
            os.replace(self.path, quarantine)
        except OSError:
            try:
                os.remove(self.path)
            except OSError as remove_exc:
                raise CacheError(
                    "cache is corrupt and could not be replaced",
                    detail=str(remove_exc),
                    hint=f"delete {self.path} manually",
                ) from remove_exc
        self.diagnostics.append(
            {
                "code": "W_CACHE_RECOVERED",
                "message": "analysis cache was corrupt and has been rebuilt",
                "detail": str(exc),
                "quarantined": os.path.basename(quarantine),
            }
        )
        try:
            self._connection = sqlite3.connect(self.path, timeout=10.0)
            self._connection.execute(
                "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            self._connection.execute(
                "CREATE TABLE IF NOT EXISTS file_facts ("
                "path TEXT PRIMARY KEY, content_hash TEXT NOT NULL, "
                "adapter_version TEXT NOT NULL, facts TEXT NOT NULL)")
            self._connection.commit()
            self._verify_meta()
        except sqlite3.DatabaseError as retry_exc:
            raise CacheError(
                "cache could not be rebuilt",
                detail=str(retry_exc),
                hint=f"delete {self.path} and retry",
            ) from retry_exc

    def _verify_meta(self) -> None:
        assert self._connection is not None
        with self._connection:
            row = self._connection.execute(
                "SELECT value FROM meta WHERE key='schema'").fetchone()
            adapter = self._connection.execute(
                "SELECT value FROM meta WHERE key='adapter'").fetchone()
            fingerprint = self._connection.execute(
                "SELECT value FROM meta WHERE key='config'").fetchone()
            if (row is None or row[0] != str(SCHEMA_VERSION)
                    or adapter is None or adapter[0] != ADAPTER_VERSION
                    or fingerprint is None or fingerprint[0] != self.fingerprint):
                self._connection.execute("DELETE FROM file_facts")
                self._connection.executemany(
                    "INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)",
                    [
                        ("schema", str(SCHEMA_VERSION)),
                        ("adapter", ADAPTER_VERSION),
                        ("config", self.fingerprint),
                    ],
                )

    def close(self) -> None:
        if self._connection is not None:
            try:
                self._connection.commit()
                self._connection.close()
            except sqlite3.Error:  # pragma: no cover - defensive
                pass
            self._connection = None

    # -- access ---------------------------------------------------------
    def get(self, rel_path: str, content_hash: str) -> FileFacts | None:
        if self._connection is None:
            return None
        try:
            row = self._connection.execute(
                "SELECT content_hash, adapter_version, facts FROM file_facts WHERE path=?",
                (rel_path,),
            ).fetchone()
        except sqlite3.DatabaseError:
            return None
        if row is None:
            self.misses += 1
            return None
        stored_hash, adapter, payload = row
        if stored_hash != content_hash or adapter != ADAPTER_VERSION:
            self.misses += 1
            return None
        try:
            data = json.loads(payload)
            facts = facts_from_dict(data)
        except (json.JSONDecodeError, TypeError, ValueError, KeyError):
            self.misses += 1
            self.diagnostics.append(
                {"code": "W_CACHE_ENTRY_INVALID", "message": "cached facts unreadable; re-extracting",
                 "path": rel_path}
            )
            return None
        self.hits += 1
        return facts

    def begin_batch(self) -> None:
        self._in_batch = True

    def commit_batch(self) -> None:
        self._in_batch = False
        if self._connection is not None:
            try:
                self._connection.commit()
            except sqlite3.DatabaseError as exc:
                self.diagnostics.append(
                    {"code": "W_CACHE_WRITE_FAILED", "message": "could not commit batch", "detail": str(exc)}
                )

    def put(self, facts: FileFacts) -> None:
        if self._connection is None:
            return
        payload = json.dumps(asdict(facts), sort_keys=True)
        params = (facts.path, facts.content_hash, ADAPTER_VERSION, payload)
        stmt = (
            "INSERT OR REPLACE INTO file_facts(path, content_hash, adapter_version, facts) "
            "VALUES(?, ?, ?, ?)"
        )
        try:
            if self._in_batch:
                self._connection.execute(stmt, params)
            else:
                with self._connection:
                    self._connection.execute(stmt, params)
        except sqlite3.DatabaseError as exc:
            self.diagnostics.append(
                {"code": "W_CACHE_WRITE_FAILED", "message": "could not persist facts", "detail": str(exc)}
            )

    def prune(self, live_paths: set[str]) -> int:
        if self._connection is None:
            return 0
        removed = 0
        try:
            rows = self._connection.execute("SELECT path FROM file_facts").fetchall()
            with self._connection:
                for (path,) in rows:
                    if path not in live_paths:
                        self._connection.execute("DELETE FROM file_facts WHERE path=?", (path,))
                        removed += 1
        except sqlite3.DatabaseError:
            return removed
        return removed

    def status(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "path": self.path,
            "exists": os.path.exists(self.path),
            "hits": self.hits,
            "misses": self.misses,
            "diagnostics": self.diagnostics,
        }
        if self._connection is not None:
            try:
                payload["entries"] = self._connection.execute(
                    "SELECT COUNT(*) FROM file_facts").fetchone()[0]
                payload["size_bytes"] = os.path.getsize(self.path) if os.path.exists(self.path) else 0
            except (sqlite3.DatabaseError, OSError):
                payload["entries"] = None
        return payload


def cache_status(root: str, *, config_fingerprint: str) -> dict[str, Any]:
    """Report on the cache **without creating it**."""
    path = cache_path(root)
    if not os.path.exists(path):
        return {
            "path": path,
            "exists": False,
            "entries": 0,
            "size_bytes": 0,
            "hits": 0,
            "misses": 0,
            "diagnostics": [],
        }
    cache = FactCache(root, config_fingerprint=config_fingerprint)
    try:
        return cache.status()
    finally:
        cache.close()


def facts_from_dict(data: dict[str, Any]) -> FileFacts:
    facts = FileFacts(
        path=data["path"],
        module=data["module"],
        status=data["status"],
        content_hash=data["content_hash"],
        error=data.get("error"),
        is_package=bool(data.get("is_package", False)),
        is_test_file=bool(data.get("is_test_file", False)),
        module_hash=data.get("module_hash", ""),
        diagnostics=list(data.get("diagnostics") or []),
    )
    facts.symbols = [SymbolFact(**symbol) for symbol in data.get("symbols", [])]
    facts.imports = [ImportFact(**item) for item in data.get("imports", [])]
    facts.calls = [CallFact(**item) for item in data.get("calls", [])]
    facts.reads = [ReadFact(**item) for item in data.get("reads", [])]
    facts.decorators = [DecoratorFact(**item) for item in data.get("decorators", [])]
    facts.sql = [SqlFact(**item) for item in data.get("sql", [])]
    facts.env_reads = [EnvReadFact(**item) for item in data.get("env_reads", [])]
    facts.config_declarations = [list(item) for item in data.get("config_declarations", [])]
    raw_exports = data.get("all_exports")
    facts.all_exports = list(raw_exports) if raw_exports is not None else None
    facts.scope_bindings = dict(data.get("scope_bindings") or {})
    facts.class_attributes = dict(data.get("class_attributes") or {})
    facts.router_prefixes = dict(data.get("router_prefixes") or {})
    facts.event_namespaces = dict(data.get("event_namespaces") or {})
    facts.language = str(data.get("language") or "python")
    facts.exports = [dict(item) for item in data.get("exports", [])]
    facts.unresolved = [dict(item) for item in data.get("unresolved", [])]
    facts.type_refs = [dict(item) for item in data.get("type_refs", [])]
    facts.service_metadata = dict(data.get("service_metadata") or {})
    return facts


def clear(root: str) -> bool:
    """Delete only Butterfly-owned cache files, after verifying the path.

    The guard is deliberately paranoid: the directory must exist, the cache must
    live in ``<root>/.butterfly/cache.sqlite3`` exactly, and nothing else is
    ever removed.
    """
    root_abs = os.path.abspath(root)
    if not os.path.isdir(root_abs):
        raise CacheError(
            f"refusing to clear: {root_abs} is not a directory",
            hint="pass --path pointing at the repository root",
        )
    directory = os.path.abspath(os.path.join(root_abs, CONFIG_DIR))
    target = os.path.abspath(os.path.join(directory, CACHE_FILE))
    if (os.path.dirname(directory) != root_abs
            or os.path.basename(directory) != CONFIG_DIR
            or os.path.basename(target) != CACHE_FILE):
        raise CacheError("refusing to clear a path that is not the Butterfly cache")
    removed = False
    for suffix in ("", "-wal", "-shm"):
        candidate = target + suffix
        if os.path.exists(candidate):
            os.remove(candidate)
            removed = True
    return removed
