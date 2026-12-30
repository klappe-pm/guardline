"""The checks one continuous integration run makes: the added lines and each commit message.

``guardline ci`` scans the lines the range adds and then every commit message of the
range. Each message is scanned on its own and whole. Joining the messages into one file
lets one message change how the next is read: with ``scan --commit-msg`` a scissors line
in one message hides every message after it.
"""

from __future__ import annotations

import copy
import fnmatch
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

from guardline.diffscan import AddedFile, git_diff, parse_added_lines, scan_added
from guardline.engine import Scanner
from guardline.gitrange import CommitRange, commit_label, commit_messages, empty_tree
from guardline.model import Finding


def without_excluded(added: Sequence[AddedFile], patterns: Sequence[str]) -> list[AddedFile]:
    """Drop the files the configured ``exclude`` globs name.

    A pattern is matched against the whole path, as git prints it from the top of the
    repository, and against the file name: the same two matches ``guardline scan`` makes.
    """
    return [
        item
        for item in added
        if not any(
            fnmatch.fnmatch(item.path, pattern)
            or fnmatch.fnmatch(PurePosixPath(item.path).name, pattern)
            for pattern in patterns
        )
    ]


def message_scanner(scanner: Scanner) -> Scanner:
    """Return the scanner for commit messages: the same rules, with no exception switched on.

    A quoted line in a fenced block and a ``session-link:`` key line are exceptions for
    documents. Neither reaches a commit message.
    """
    strict = copy.copy(scanner)
    strict.allow_fenced_attribution = False
    strict.allow_session_link_field = False
    return strict


def scan_messages(scanner: Scanner, messages: Sequence[tuple[str, str]]) -> list[Finding]:
    """Scan each (commit id, message) on its own and label findings with the commit."""
    strict = message_scanner(scanner)
    findings: list[Finding] = []
    for commit_id, message in messages:
        findings.extend(strict.scan_text(message, commit_label(commit_id)))
    return findings


def scan_run(
    scanner: Scanner,
    repo: Path,
    commits: CommitRange,
    *,
    paths: Sequence[str] = (),
    exclude: Sequence[str] = (),
) -> list[Finding]:
    """Scan what the range adds: first the added lines of its files, then its commit messages.

    Raises:
        GuardlineError: git fails. Nothing is reported as clean in that case.
    """
    base = commits.base or empty_tree(repo)
    diff = git_diff(repo, base=base, head=commits.head, paths=paths)
    added = without_excluded(parse_added_lines(diff), exclude)
    return [
        *scan_added(scanner, added),
        *scan_messages(scanner, commit_messages(repo, commits)),
    ]
