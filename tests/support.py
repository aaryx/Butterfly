"""Shared test helpers.

Every scenario is a real two-commit Git history built in a temporary directory,
so the tests exercise the same code path a user does.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
COMMERCE = FIXTURES / "butterfly-commerce-lab"
SCENARIOS = FIXTURES / "scenarios"

sys.path.insert(0, str(ROOT))

GIT_ENV = {
    "GIT_AUTHOR_NAME": "Butterfly Lab",
    "GIT_AUTHOR_EMAIL": "lab@example.com",
    "GIT_COMMITTER_NAME": "Butterfly Lab",
    "GIT_COMMITTER_EMAIL": "lab@example.com",
    "GIT_AUTHOR_DATE": "2026-01-01T00:00:00+0000",
    "GIT_COMMITTER_DATE": "2026-01-01T00:00:00+0000",
}


def run_git(repo: Path | str, *args: str) -> str:
    env = dict(os.environ, **GIT_ENV)
    result = subprocess.run(
        ["git", "-C", str(repo), "-c", "core.hooksPath=" + os.devnull, *args],
        capture_output=True,
        text=True,
        env=env,
    )
    if result.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {result.stderr}")
    return result.stdout


def apply_overlay(repo: Path, scenario: str) -> None:
    source = SCENARIOS / scenario
    overlay = source / "overlay"
    if overlay.is_dir():
        for item in sorted(overlay.rglob("*")):
            if not item.is_file():
                continue
            relative = item.relative_to(overlay)
            target = repo / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(item, target)
    delete_list = source / "DELETE"
    if delete_list.is_file():
        for line in delete_list.read_text(encoding="utf-8").splitlines():
            entry = line.strip()
            if not entry or entry.startswith("#"):
                continue
            target = repo / entry
            if target.exists():
                target.unlink()


def build_repo(base: Path, *, scenario: str | None = None) -> Path:
    repo = base / "repo"
    shutil.copytree(COMMERCE, repo)
    # Generated analysis artefacts are ignored working-tree state. Running the
    # README quick start against the fixture in place creates them there, so they
    # must never be copied into a scenario: a stale index/cache from another tree
    # must not decide what a test sees. Tracked files (e.g. workflows.json) stay.
    for generated in (
        ".butterfly/index.json",
        ".butterfly/cache.sqlite3",
        ".butterfly/last-analysis.json",
        ".butterfly/.gitignore",
    ):
        (repo / generated).unlink(missing_ok=True)
    run_git(repo, "init", "-q")
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-qm", "base")
    if scenario is not None:
        apply_overlay(repo, scenario)
        run_git(repo, "add", "-A")
        run_git(repo, "commit", "-qm", f"scenario {scenario}")
    return repo


def commit_all(repo: Path, message: str) -> str:
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-qm", message)
    return run_git(repo, "rev-parse", "HEAD").strip()


def head(repo: Path) -> str:
    return run_git(repo, "rev-parse", "HEAD").strip()


def cli(repo: Path, *args: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    env.pop("BUTTERFLY_DEBUG", None)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, "-m", "butterfly", "--path", str(repo), *args],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(ROOT),
    )


def cli_json(repo: Path, *args: str) -> tuple[int, Any, str]:
    result = cli(repo, *args, "--format", "json")
    if result.returncode not in (0, 1, 4):
        return result.returncode, None, result.stderr
    try:
        return result.returncode, __import__("json").loads(result.stdout), result.stderr
    except ValueError:
        return result.returncode, None, result.stdout + result.stderr


class TempRepoCase(unittest.TestCase):
    """Base class providing a temporary directory and repository factory."""

    scenario: str | None = None

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="butterfly-test-")
        self.tmp = Path(self._tmp.name)
        self.repo = build_repo(self.tmp, scenario=self.scenario)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def base_rev(self) -> str:
        return head(self.repo) if self.scenario is None else run_git(
            self.repo, "rev-parse", "HEAD~1").strip()
