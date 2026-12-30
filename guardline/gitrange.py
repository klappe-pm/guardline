"""Resolve the commits a continuous integration run covers and read their messages.

A run names a base and a head. The base can be missing (a branch-creation push sends an
all-zero id), so the range falls back to the commits not on the default branch, and to
the whole history when that cannot be told. A range that cannot be resolved is an error
and never an empty range, because an empty range would pass everything. The module runs
``git`` with an argument list, never through a shell, and never contacts a remote.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from guardline.diffscan import GIT_TIMEOUT_SECONDS
from guardline.errors import GuardlineError

DEFAULT_REF = "origin/main"
"""The branch a run falls back to when it has no base commit."""
SHORT_ID = 12
"""How many characters of a commit id a finding shows."""
_ZERO = re.compile(r"0+")
_COMMIT_ID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


@dataclass(frozen=True)
class CommitRange:
    """The commits one run covers.

    Attributes:
        base: the resolved commit the run compares against, or None for the whole
            history of ``head``.
        head: the resolved commit the run ends at.
    """

    base: str | None
    head: str


def _git(repo: Path, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    command = ["git", "--no-replace-objects", "-C", str(repo), *args]
    try:
        return subprocess.run(  # noqa: S603 (fixed argument list, no shell)
            command,
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise GuardlineError(f"cannot run git: {error.__class__.__name__}") from None


def is_missing(revision: str | None) -> bool:
    """Return True for no base at all: nothing, an empty value or an all-zero id."""
    return not revision or bool(_ZERO.fullmatch(revision))


def resolve_commit(repo: Path, revision: str) -> str | None:
    """Return the full id of the commit ``revision`` names, or None when git has no such commit.

    Raises:
        GuardlineError: git cannot run, or the revision looks like an option.
    """
    if revision.startswith("-"):
        raise GuardlineError("a revision must not start with a dash")
    done = _git(repo, "rev-parse", "--verify", "--quiet", f"{revision}^{{commit}}")
    found = done.stdout.strip()
    return found if done.returncode == 0 and _COMMIT_ID.fullmatch(found) else None


def resolve_range(
    repo: Path, base: str | None, head: str = "HEAD", default_ref: str = DEFAULT_REF
) -> CommitRange:
    """Resolve the base and the head of a run to commits.

    A base that is missing (see ``is_missing``) falls back to the merge base of
    ``default_ref`` and the head. When ``default_ref`` does not exist, shares no history
    with the head, or already holds the head, the range is the whole history of the head.

    Raises:
        GuardlineError: the head or a named base is not a commit in this repository, or
            the repository is a shallow clone, whose history cannot be trusted to hold
            every commit of the range.
    """
    head_id = resolve_commit(repo, head)
    if head_id is None:
        raise GuardlineError(
            "cannot resolve the head commit; is this a git repository, and was the commit fetched?"
        )
    if _git(repo, "rev-parse", "--is-shallow-repository").stdout.strip() != "false":
        raise GuardlineError(
            "the repository is a shallow clone, so the commit range cannot be trusted; "
            "fetch the full history (fetch-depth: 0 in actions/checkout)"
        )
    if base is not None and not is_missing(base):
        base_id = resolve_commit(repo, base)
        if base_id is None:
            raise GuardlineError(
                "cannot resolve the base commit; it is not in this repository "
                "(a force push drops it, and so does a partial fetch)"
            )
        return CommitRange(base_id, head_id)
    fallback = resolve_commit(repo, default_ref)
    if fallback is None:
        return CommitRange(None, head_id)
    merge_base = _git(repo, "merge-base", fallback, head_id).stdout.strip()
    if not _COMMIT_ID.fullmatch(merge_base) or merge_base == head_id:
        return CommitRange(None, head_id)
    return CommitRange(merge_base, head_id)


def empty_tree(repo: Path) -> str:
    """Return the id of the empty tree, in the object format of this repository.

    Raises:
        GuardlineError: git cannot compute it.
    """
    done = _git(repo, "hash-object", "-t", "tree", "--stdin", stdin="")
    found = done.stdout.strip()
    if done.returncode != 0 or not _COMMIT_ID.fullmatch(found):
        raise GuardlineError("git could not name the empty tree; is this a git repository?")
    return found


def commit_messages(repo: Path, commits: CommitRange) -> list[tuple[str, str]]:
    """Return (commit id, message) for every commit of the range, newest first.

    Each message is the one git stores, whole. Nothing is cut at a scissors line: a
    stored message is published as it is.

    Raises:
        GuardlineError: git fails or prints something that is not a list of commits.
    """
    spec = f"{commits.base}..{commits.head}" if commits.base else commits.head
    done = _git(
        repo,
        "-c",
        "log.showSignature=false",
        "log",
        "-z",
        "--no-color",
        "--no-notes",
        "--encoding=UTF-8",
        "--format=%H%n%B",
        spec,
        "--",
    )
    if done.returncode != 0:
        raise GuardlineError("git log failed; the commit range could not be read")
    messages: list[tuple[str, str]] = []
    for record in done.stdout.split("\x00"):
        if not record.strip():
            continue
        commit_id, _, message = record.partition("\n")
        if not _COMMIT_ID.fullmatch(commit_id):
            raise GuardlineError("git log printed something that is not a commit")
        messages.append((commit_id, message))
    return messages


def commit_label(commit_id: str) -> str:
    """Return the source label of a commit message finding: ``commit`` and a short id."""
    return f"commit {commit_id[:SHORT_ID]}"
