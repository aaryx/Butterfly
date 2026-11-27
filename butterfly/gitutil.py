"""Read-only Git integration.

Only plumbing that never mutates the repository is used. Arguments are passed as
an argument vector (never a shell string) and untrusted values are validated so
a hostile ref name cannot be interpreted as an option.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from typing import Iterable

from .errors import GitError

_REF_RE = re.compile(r"^[A-Za-z0-9._/@^~{}+\-]{1,255}$")


def validate_ref(ref: str) -> str:
    """Reject refs that could be mistaken for options or paths."""
    candidate = ref.strip()
    if not candidate or candidate.startswith("-") or not _REF_RE.match(candidate):
        raise GitError(
            f"invalid Git reference: {ref!r}",
            hint="use a commit, branch, tag or revision expression without shell metacharacters",
        )
    return candidate


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_ASKPASS": "echo",
            "LC_ALL": "C",
        }
    )
    # Never let a repository's own configuration run an external diff or hook.
    for var in (
        "GIT_EXTERNAL_DIFF",
        "GIT_DIFF_OPTS",
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_COMMON_DIR",
        "GIT_SSH_COMMAND",
    ):
        env.pop(var, None)
    return env


@dataclass
class GitResult:
    args: list[str]
    returncode: int
    stdout: bytes
    stderr: str


def run_git(repo: str, args: Iterable[str], *, input_bytes: bytes | None = None,
            timeout: int = 60, check: bool = True) -> GitResult:
    arg_list = [str(a) for a in args]
    argv = [
        "git",
        "--no-optional-locks",
        "-c", "core.fsmonitor=false",
        "-c", "core.hooksPath=" + os.devnull,
        "-c", "diff.external=",
    ] + arg_list
    try:
        proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
            argv,
            cwd=repo,
            input=input_bytes,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_env(),
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise GitError("git executable not found on PATH", hint="install Git to use change analysis") from exc
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"git {arg_list} timed out after {timeout}s") from exc
    stderr = proc.stderr.decode("utf-8", errors="replace").strip()
    result = GitResult(arg_list, proc.returncode, proc.stdout, stderr)
    if check and proc.returncode != 0:
        cmd_name = arg_list[0] if arg_list else "git"
        raise GitError(
            f"git {cmd_name} failed (exit {proc.returncode})",
            detail=stderr[:800] or None,
        )
    return result


def is_repository(path: str) -> bool:
    try:
        result = run_git(path, ["rev-parse", "--is-inside-work-tree"], check=False, timeout=20)
    except GitError:
        return False
    return result.returncode == 0 and result.stdout.strip() == b"true"


def git_dir(path: str) -> str | None:
    result = run_git(path, ["rev-parse", "--show-toplevel"], check=False, timeout=20)
    if result.returncode != 0:
        return None
    return result.stdout.decode("utf-8", errors="replace").strip() or None


def rev_parse(repo: str, rev: str) -> str:
    ref = validate_ref(rev)
    result = run_git(repo, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], check=False)
    if result.returncode != 0:
        raise GitError(
            f"cannot resolve Git reference: {ref}",
            hint="check the branch/tag name, or fetch the missing history "
                 "(shallow clones may not contain the base commit)",
        )
    return result.stdout.decode("ascii", errors="replace").strip()


def head_commit(repo: str) -> str | None:
    result = run_git(repo, ["rev-parse", "--verify", "--quiet", "HEAD"], check=False)
    if result.returncode != 0:
        return None
    return result.stdout.decode("ascii", errors="replace").strip()


def merge_base(repo: str, base: str, head: str) -> str | None:
    result = run_git(repo, ["merge-base", validate_ref(base), validate_ref(head)], check=False)
    if result.returncode != 0:
        return None
    return result.stdout.decode("ascii", errors="replace").strip() or None


def ls_tree(repo: str, rev: str) -> list[tuple[str, str]]:
    """Return ``(path, blob_sha)`` for every file in the tree."""
    result = run_git(repo, ["ls-tree", "-r", "-z", "--full-tree", validate_ref(rev)])
    entries: list[tuple[str, str]] = []
    for chunk in result.stdout.split(b"\x00"):
        if not chunk:
            continue
        meta, _, path = chunk.partition(b"\t")
        parts = meta.split(b" ")
        if len(parts) < 3:
            continue
        mode, kind, sha = parts[0], parts[1], parts[2]
        if kind != b"blob":
            continue
        if mode in (b"120000",):  # symlinks in the tree: never followed
            continue
        entries.append((path.decode("utf-8", errors="surrogateescape"), sha.decode("ascii")))
    return sorted(entries)


def cat_file_batch(repo: str, specs: Iterable[str]) -> dict[str, bytes | None]:
    """Read many objects in one process. ``specs`` are ``rev:path`` or ``:path``."""
    spec_list = list(specs)
    if not spec_list:
        return {}
    payload = "\n".join(spec_list) + "\n"
    result = run_git(repo, ["cat-file", "--batch"], input_bytes=payload.encode("utf-8",
                                                                              errors="surrogateescape"))
    out: dict[str, bytes | None] = {}
    data = result.stdout
    index = 0
    for spec in spec_list:
        newline = data.find(b"\n", index)
        if newline < 0:
            out[spec] = None
            continue
        header = data[index:newline]
        index = newline + 1
        if header.endswith(b" missing") or b" missing" in header:
            out[spec] = None
            continue
        parts = header.rsplit(b" ", 2)
        if len(parts) < 3:
            out[spec] = None
            continue
        try:
            size = int(parts[2])
        except ValueError:
            out[spec] = None
            continue
        out[spec] = data[index:index + size]
        index += size + 1
    return out


def diff_name_status(repo: str, *, cached: bool = False, base: str | None = None,
                     head: str | None = None) -> list[tuple[str, str]]:
    """Return ``(status, path)`` pairs. Status is Git's letter (A/M/D/R/T)."""
    args = ["diff", "--name-status", "-z", "--no-renames", "--no-ext-diff", "--no-textconv"]
    if cached:
        args.append("--cached")
    if base and head:
        args.extend([validate_ref(base), validate_ref(head)])
    result = run_git(repo, args)
    chunks = [c for c in result.stdout.split(b"\x00") if c]
    pairs: list[tuple[str, str]] = []
    index = 0
    while index < len(chunks):
        status = chunks[index].decode("ascii", errors="replace")[:1] or "M"
        path = (chunks[index + 1] if index + 1 < len(chunks) else b"").decode(
            "utf-8", errors="surrogateescape")
        pairs.append((status, path))
        index += 2
    return pairs


def untracked_files(repo: str) -> list[str]:
    result = run_git(repo, ["ls-files", "-z", "--others", "--exclude-standard"])
    return sorted(
        p.decode("utf-8", errors="surrogateescape") for p in result.stdout.split(b"\x00") if p
    )


def index_files(repo: str) -> list[str]:
    result = run_git(repo, ["ls-files", "-z", "--cached"])
    return sorted(
        p.decode("utf-8", errors="surrogateescape") for p in result.stdout.split(b"\x00") if p
    )


def is_shallow(repo: str) -> bool:
    result = run_git(repo, ["rev-parse", "--is-shallow-repository"], check=False)
    return result.stdout.strip() == b"true"


def has_unmerged(repo: str) -> bool:
    result = run_git(repo, ["ls-files", "-z", "--unmerged"], check=False)
    return bool(result.stdout.strip())


def working_tree_status(repo: str) -> list[tuple[str, str]]:
    result = run_git(repo, ["status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all"])
    entries: list[tuple[str, str]] = []
    for chunk in result.stdout.split(b"\x00"):
        if len(chunk) < 4:
            continue
        status = chunk[:2].decode("ascii", errors="replace")
        path = chunk[3:].decode("utf-8", errors="surrogateescape")
        entries.append((status.strip() or "M", path))
    return entries


def rev_list(repo: str, rev_range: str = "HEAD", *, max_count: int = 20) -> list[tuple[str, str]]:
    """Return ``(commit_sha, subject)`` pairs in oldest-to-newest order."""
    if ".." in rev_range:
        left, right = rev_range.split("..", 1)
        range_arg = f"{validate_ref(left)}..{validate_ref(right)}"
    else:
        range_arg = validate_ref(rev_range)
    cap = max(1, min(int(max_count), 100))
    result = run_git(
        repo,
        ["log", "--reverse", f"-n{cap}", "--format=%H%x09%s", range_arg],
        check=True,
    )
    out: list[tuple[str, str]] = []
    for line in result.stdout.decode("utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        sha, _, subj = line.partition("\t")
        out.append((sha.strip(), subj.strip()))
    return out
