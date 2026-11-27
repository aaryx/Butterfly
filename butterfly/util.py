"""Small deterministic helpers shared across the engine."""

from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Any, Iterable

#: Characters that must never appear unescaped in a single-line diagnostic:
#: ASCII C0 controls (including \n/\r), DEL, C1 controls (\x80-\x9f), and Unicode bidi overrides.
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="surrogatepass")).hexdigest()


def short_hash(text: str, length: int = 12) -> str:
    return sha256_text(text)[:length]


def canonical_json(obj: Any) -> str:
    """Serialise deterministically: sorted keys, no insignificant whitespace."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def pretty_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def stable_digest(parts: Iterable[str]) -> str:
    """Digest of an ordered sequence, unambiguous about boundaries."""
    h = hashlib.sha256()
    for part in parts:
        encoded = part.encode("utf-8", errors="surrogatepass")
        h.update(str(len(encoded)).encode("ascii"))
        h.update(b":")
        h.update(encoded)
        h.update(b";")
    return h.hexdigest()


def sanitize(text: str, limit: int = 300) -> str:
    """Make untrusted text safe to print on one line of a terminal.

    Repository content is untrusted input: strip control characters and bound
    the length so a hostile file name cannot inject terminal escape sequences
    into a report.
    """
    cleaned = _CONTROL_RE.sub("?", str(text))
    if len(cleaned) > limit:
        cleaned = cleaned[: limit - 1] + "\u2026"
    return cleaned


def to_posix(path: str) -> str:
    """Normalise separators so identifiers are identical across platforms."""
    return path.replace("\\", "/")


def decode_text(data: bytes) -> tuple[str | None, str, str | None]:
    """Decode repository bytes without ever raising.

    Returns ``(text, encoding, diagnostic)``. ``text`` is ``None`` when the
    content is not decodable as text; the diagnostic explains why instead of
    the caller silently dropping the file.
    """
    if b"\x00" in data[:8192]:
        return None, "binary", "content contains NUL bytes"
    try:
        return data.decode("utf-8-sig"), "utf-8", None
    except UnicodeDecodeError as exc:
        try:
            return (
                data.decode("cp1252"),
                "cp1252",
                f"not valid UTF-8 ({exc.reason} at byte {exc.start}); decoded as cp1252",
            )
        except UnicodeDecodeError:
            return None, "unknown", "not decodable as UTF-8 or cp1252"


def is_within(root: str, candidate: str) -> bool:
    """True when ``candidate`` resolves inside ``root`` (case-aware on Windows)."""
    root_abs = os.path.normcase(os.path.realpath(root))
    cand_abs = os.path.normcase(os.path.realpath(candidate))
    if cand_abs == root_abs:
        return True
    return cand_abs.startswith(root_abs + os.sep)


_SECRET_ASSIGN_RE = re.compile(
    r"(?i)(\b(?:api_?key|secret(?:_?key)?|token|password|passwd|private_?key|access_?key|auth_?token"
    r"|client_?secret|signing_?key|credential|cookie|jwt)\b\s*[:=]\s*)([\"']?)([^\"'\s&;]{4,})\2"
)
_SECRET_URL_USERINFO_RE = re.compile(r"(https?://)([^:\s/@]+):([^@\s/]+)@")
_SECRET_BEARER_RE = re.compile(r"(?i)(authorization\s*[:=]\s*[\"']?bearer\s+|bearer\s+)([^\s\"']+)")
_SECRET_TOKEN_RE = re.compile(
    r"\b(ghp_[A-Za-z0-9]{16,}|sk-[A-Za-z0-9]{16,}|xox[baprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16})\b"
)
_SECRET_PEM_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")


def redact_secrets(text: str) -> str:
    """Scrub likely credentials, query tokens, URL userinfo, and key material from untrusted text."""
    scrubbed = _SECRET_URL_USERINFO_RE.sub(r"\1\2:[REDACTED]@", text)
    scrubbed = _SECRET_ASSIGN_RE.sub(r"\1\2[REDACTED]\2", scrubbed)
    scrubbed = _SECRET_BEARER_RE.sub(r"\1[REDACTED]", scrubbed)
    scrubbed = _SECRET_TOKEN_RE.sub("[REDACTED]", scrubbed)
    if _SECRET_PEM_RE.search(scrubbed):
        return "[REDACTED PRIVATE KEY MATERIAL]"
    return scrubbed


def clamp_int(value: Any, *, default: int, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return max(minimum, min(maximum, value))
