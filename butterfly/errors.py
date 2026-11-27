"""Typed errors with a stable exit-code contract.

Exit codes (documented in docs/CLI_SPECIFICATION.md):
  0 success
  1 policy violation
  2 invalid invocation or configuration
  3 internal or operational failure
  4 incomplete analysis that prevents a required decision
"""

from __future__ import annotations

from typing import Any


class ButterflyError(Exception):
    """Base class for all expected failures.

    ``code`` is a stable machine-readable identifier. ``hint`` is an actionable
    suggestion shown to humans and never contains repository source.
    """

    code = "E_INTERNAL"
    exit_code = 3

    def __init__(
        self,
        message: str,
        *,
        detail: str | None = None,
        hint: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.hint = hint
        self.context = context or {}

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.detail:
            payload["detail"] = self.detail
        if self.hint:
            payload["hint"] = self.hint
        if self.context:
            payload["context"] = self.context
        return payload

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.message


class UsageError(ButterflyError):
    """Invalid command line invocation."""

    code = "E_USAGE"
    exit_code = 2


class ConfigError(ButterflyError):
    """Invalid or unsafe configuration."""

    code = "E_CONFIG"
    exit_code = 2


class GitError(ButterflyError):
    """A read-only Git operation failed."""

    code = "E_GIT"
    exit_code = 3


class PatchError(ButterflyError):
    """A patch could not be applied exactly (never applied partially)."""

    code = "E_PATCH"
    exit_code = 2


class CacheError(ButterflyError):
    """The analysis cache is unusable and could not be rebuilt."""

    code = "E_CACHE"
    exit_code = 3


class SecurityViolation(ButterflyError):
    """Analysis attempted to escape the authorised repository scope."""

    code = "E_SECURITY"
    exit_code = 3


class IncompleteAnalysis(ButterflyError):
    """Analysis was incomplete and the caller demanded a decision anyway."""

    code = "E_INCOMPLETE"
    exit_code = 4
