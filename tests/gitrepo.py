"""Throwaway local git repositories for the tests that read commits."""

from __future__ import annotations

import subprocess
from pathlib import Path

SCISSORS_LINE = "# ------------------------ >8 ------------------------"
"""The line git writes above the diff of ``git commit -v``."""


def git(repo: Path, *args: str, stdin: str | None = None) -> str:
    """Run git in ``repo`` with a fixed identity, no hooks and no signing; return its output."""
    done = subprocess.run(  # noqa: S603 (fixed argument list, no shell)
        [  # noqa: S607
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=T",
            "-c",
            "user.email=t@example.com",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        input=stdin,
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def init(repo: Path, *options: str) -> Path:
    """Create a repository on the branch ``main`` and return its directory."""
    repo.mkdir(parents=True, exist_ok=True)
    git(repo, "init", "-q", "-b", "main", *options)
    return repo


def commit(repo: Path, message: str, files: dict[str, str] | None = None) -> str:
    """Commit ``files`` (name to text) with exactly ``message`` and return the commit id."""
    for name, text in (files or {}).items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        git(repo, "add", "--", name)
    git(repo, "commit", "-q", "--allow-empty", "--cleanup=verbatim", "-F", "-", stdin=message)
    return git(repo, "rev-parse", "HEAD")
