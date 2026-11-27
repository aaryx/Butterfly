"""Configuration loading and validation.

Configuration is data, so it is validated strictly: unknown keys are rejected
rather than ignored (a typo must not silently disable an exclusion rule).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any

from .errors import ConfigError
from .util import clamp_int

CONFIG_DIR = ".butterfly"
CONFIG_FILE = "config.json"
POLICY_FILE = "policy.json"
WORKFLOWS_FILE = "workflows.json"
LAST_ANALYSIS_FILE = "last-analysis.json"
CACHE_FILE = "cache.sqlite3"
EVIDENCE_FILE = "evidence.json"

ALLOWED_KEYS = {
    "schema_version",
    "roots",
    "exclude",
    "max_file_bytes",
    "max_files",
    "follow_symlinks",
    "untracked",
    "respect_gitignore",
    "include_generated",
    "traversal",
    "languages",
}

ALLOWED_TRAVERSAL_KEYS = {
    "max_depth",
    "max_nodes",
    "max_findings",
    "max_paths",
}


@dataclass
class TraversalPolicy:
    """Explicit analysis budgets. Hitting one truncates and is reported."""

    max_depth: int = 8
    max_nodes: int = 2000
    max_findings: int = 500
    max_paths: int = 3

    def to_dict(self) -> dict[str, int]:
        return {
            "max_depth": self.max_depth,
            "max_nodes": self.max_nodes,
            "max_findings": self.max_findings,
            "max_paths": self.max_paths,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TraversalPolicy":
        if not isinstance(data, dict):
            raise ConfigError("traversal must be an object", hint="use {\"max_depth\": 8, ...}")
        unknown = set(data) - ALLOWED_TRAVERSAL_KEYS
        if unknown:
            raise ConfigError(
                f"unknown traversal key(s): {', '.join(sorted(unknown))}",
                hint=f"allowed: {', '.join(sorted(ALLOWED_TRAVERSAL_KEYS))}",
            )
        return cls(
            max_depth=clamp_int(data.get("max_depth"), default=8, minimum=1, maximum=64),
            max_nodes=clamp_int(data.get("max_nodes"), default=2000, minimum=1, maximum=1_000_000),
            max_findings=clamp_int(data.get("max_findings"), default=500, minimum=1, maximum=100_000),
            max_paths=clamp_int(data.get("max_paths"), default=3, minimum=1, maximum=32),
        )


@dataclass
class Config:
    schema_version: int = 1
    roots: list[str] = field(default_factory=lambda: ["."])
    exclude: list[str] = field(default_factory=list)
    max_file_bytes: int = 2_000_000
    max_files: int = 200_000
    follow_symlinks: bool = False
    untracked: bool = True
    respect_gitignore: bool = True
    include_generated: bool = False
    traversal: TraversalPolicy = field(default_factory=TraversalPolicy)
    languages: list[str] = field(default_factory=lambda: ["python"])
    source_path: str | None = None

    # -- validation -----------------------------------------------------
    @classmethod
    def from_dict(cls, data: dict[str, Any], *, source_path: str | None = None) -> "Config":
        if not isinstance(data, dict):
            raise ConfigError("configuration root must be a JSON object")
        unknown = set(data) - ALLOWED_KEYS
        if unknown:
            raise ConfigError(
                f"unknown configuration key(s): {', '.join(sorted(unknown))}",
                hint=f"allowed keys: {', '.join(sorted(ALLOWED_KEYS))}",
            )
        roots = data.get("roots", ["."])
        if not isinstance(roots, list) or not roots or not all(isinstance(r, str) and r for r in roots):
            raise ConfigError("roots must be a non-empty list of strings")
        exclude = data.get("exclude", [])
        if not isinstance(exclude, list) or not all(isinstance(e, str) for e in exclude):
            raise ConfigError("exclude must be a list of strings")
        languages = data.get("languages", ["python"])
        if not isinstance(languages, list) or not all(isinstance(lang, str) for lang in languages):
            raise ConfigError("languages must be a list of strings")
        unknown_langs = sorted(set(languages) - {"python", "typescript", "javascript"})
        if unknown_langs:
            raise ConfigError(
                f"unsupported language(s) requested: {', '.join(unknown_langs)}",
                hint="currently supported: python, typescript, javascript",
            )
        for raw_root in roots:
            normalised = raw_root.replace("\\", "/")
            absolute = (
                os.path.isabs(raw_root)
                or normalised.startswith("/")
                or (len(normalised) > 1 and normalised[1] == ":")
            )
            if absolute or ".." in normalised.split("/"):
                raise ConfigError(
                    f"analysis root escapes the repository: {raw_root}",
                    hint="roots are repository-relative; '..' and absolute paths are rejected",
                )
        return cls(
            schema_version=clamp_int(data.get("schema_version"), default=1, minimum=1, maximum=1),
            roots=list(roots),
            exclude=list(exclude),
            max_file_bytes=clamp_int(
                data.get("max_file_bytes"), default=2_000_000, minimum=1024, maximum=256_000_000
            ),
            max_files=clamp_int(data.get("max_files"), default=200_000, minimum=1, maximum=5_000_000),
            follow_symlinks=bool(data.get("follow_symlinks", False)),
            untracked=bool(data.get("untracked", True)),
            respect_gitignore=bool(data.get("respect_gitignore", True)),
            include_generated=bool(data.get("include_generated", False)),
            traversal=TraversalPolicy.from_dict(data.get("traversal", {}) or {}),
            languages=list(languages),
            source_path=source_path,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "roots": self.roots,
            "exclude": self.exclude,
            "max_file_bytes": self.max_file_bytes,
            "max_files": self.max_files,
            "follow_symlinks": self.follow_symlinks,
            "untracked": self.untracked,
            "respect_gitignore": self.respect_gitignore,
            "include_generated": self.include_generated,
            "traversal": self.traversal.to_dict(),
            "languages": self.languages,
        }

    def fingerprint(self) -> str:
        """Configuration identity used in cache keys."""
        from .util import stable_digest

        payload = {
            "roots": sorted(self.roots),
            "exclude": sorted(self.exclude),
            "max_file_bytes": self.max_file_bytes,
            "max_files": self.max_files,
            "follow_symlinks": self.follow_symlinks,
            "respect_gitignore": self.respect_gitignore,
            "include_generated": self.include_generated,
            "languages": sorted(self.languages),
            "traversal": self.traversal.to_dict(),
        }
        return stable_digest([json.dumps(payload, sort_keys=True)])


def config_path(root: str) -> str:
    return os.path.join(root, CONFIG_DIR, CONFIG_FILE)


def load_config(root: str) -> Config:
    """Load configuration, or return defaults when no file exists."""
    path = config_path(root)
    if not os.path.exists(path):
        return Config()
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"configuration is not valid JSON: {os.path.basename(path)} line {exc.lineno}",
            hint="fix the JSON or delete .butterfly/config.json to use defaults",
        ) from exc
    except OSError as exc:
        raise ConfigError(f"cannot read configuration: {exc.strerror}") from exc
    return Config.from_dict(data, source_path=path)


def write_default_config(root: str, *, overwrite: bool = False) -> str:
    """Create a default configuration file. Never destroys user data."""
    directory = os.path.join(root, CONFIG_DIR)
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, CONFIG_FILE)
    if os.path.exists(path) and not overwrite:
        return path
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(Config().to_dict(), handle, indent=2, sort_keys=True)
        handle.write("\n")
    return path
