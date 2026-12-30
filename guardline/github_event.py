"""Check the text one GitHub event published.

``guardline github-event`` reads the event GitHub Actions hands a job and judges what a
person or an agent typed on GitHub: a pull request's title and body, each commit message
of the pull request or the push, an issue's title and body, and the body of a comment or
a review. The event is data. An event that cannot be read, an event this module does not
know and a commit range that cannot be resolved are errors, never a clean result.

Text inside a closed fenced code block of a title, a body or a comment is quoted, not
authored, so the attribution family skips it. Every other family judges the whole text,
because a credential in a code block is still published. A commit message gets no such
exception.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from guardline.cicheck import scan_messages
from guardline.engine import ATTRIBUTION_FAMILY, Scanner
from guardline.errors import GuardlineError
from guardline.fileio import FileRefused, read_small_file
from guardline.gitrange import commit_label, commit_messages, is_missing, resolve_range
from guardline.model import Finding

MAX_EVENT_BYTES = 32 * 1024 * 1024
"""Largest event file read. GitHub caps a webhook payload at 25 MB."""
COMMENT_EVENTS = ("issue_comment", "pull_request_review_comment", "pull_request_review")
"""Events whose text stays on the page after a later edit of the pull request."""
EVENTS = ("pull_request", "push", "issues", *COMMENT_EVENTS)
"""The events ``check_event`` knows."""
# Applied after the block quote markers are removed (see _quote_depth).
_FENCE = re.compile(r"^( {0,3})(`{3,}|~{3,})(.*)$")
_QUOTE_MARKER = re.compile(r"^ {0,3}> ?")
_COMMIT_ID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_LINK = re.compile(r"https://[A-Za-z0-9./_#?=&%-]{1,400}")


class EventError(GuardlineError):
    """The event cannot be read or judged. The message never quotes the event's text."""


@dataclass(frozen=True)
class EventResult:
    """What one event check found.

    Attributes:
        findings: one per rule firing; ``source`` names the place, such as
            ``pull_request.body`` or ``commit 1a2b3c4d5e6f``.
        places: every place that was judged, in order, so a run can show what it read.
        link: the address of the comment, review or issue the event is about, or None.
    """

    findings: tuple[Finding, ...]
    places: tuple[str, ...]
    link: str | None = None


def read_event(path: Path) -> dict[str, Any]:
    """Read the event file as a JSON object.

    Raises:
        EventError: the file is missing, is not a regular file, is too large, or does
            not hold a JSON object.
    """
    try:
        payload = json.loads(read_small_file(path, MAX_EVENT_BYTES).decode("utf-8"))
    except FileRefused as refusal:
        raise EventError(f"cannot read the event file: {refusal}") from None
    except (OSError, ValueError, RecursionError) as error:
        raise EventError(f"cannot read the event file: {error.__class__.__name__}") from None
    if not isinstance(payload, dict):
        raise EventError("the event file does not hold a JSON object")
    return payload


def event_base(payload: dict[str, Any]) -> str | None:
    """Return the base commit an event names: of its pull request, else of its push, else None."""
    pull_request = payload.get("pull_request")
    base = pull_request.get("base") if isinstance(pull_request, dict) else None
    found = base.get("sha") if isinstance(base, dict) else payload.get("before")
    return found if isinstance(found, str) else None


def _quote_depth(line: str) -> tuple[int, str]:
    """Return (block quote depth, the rest of the line after the markers)."""
    depth, rest = 0, line
    while True:
        match = _QUOTE_MARKER.match(rest)
        if not match:
            return depth, rest
        depth, rest = depth + 1, rest[match.end() :]


def unfenced_lines(text: str) -> list[tuple[int, str]]:
    """Return (line number, line) for every line outside a closed code fence.

    A fence opens on three or more backticks or tildes and closes on a line of the same
    character at least as long with nothing after it, inside the same container. A fence
    whose container ends first (a block quote fence followed by a line with fewer quote
    markers, an indented list fence followed by a less indented line) is treated as never
    closed. A fence that never closes exempts nothing: its lines are returned as authored.
    This errs toward reporting: an unusual layout that CommonMark would render as code is
    at worst reported, never skipped.
    """
    lines = list(enumerate(text.split("\n"), start=1))
    kept: list[tuple[int, str]] = []
    pending: list[tuple[int, str]] = []
    opener: tuple[str, int, int] | None = None  # (fence, quote depth, indent)
    index = 0
    while index < len(lines):
        number, line = lines[index]
        depth, rest = _quote_depth(line)
        match = _FENCE.match(rest)
        if opener is None:
            if match and not (match.group(2)[0] == "`" and "`" in match.group(3)):
                opener = (match.group(2), depth, len(match.group(1)))
                pending = [(number, line)]
            else:
                kept.append((number, line))
            index += 1
            continue
        fence, open_depth, indent = opener
        leading = len(rest) - len(rest.lstrip(" "))
        if depth < open_depth or (indent and rest.strip() and leading < indent):
            # The container ended before the fence closed: nothing is exempt, and this
            # line is judged again outside the fence.
            kept.extend(pending)
            opener, pending = None, []
            continue
        pending.append((number, line))
        if (
            match
            and depth == open_depth
            and match.group(2)[0] == fence[0]
            and len(match.group(2)) >= len(fence)
            and not match.group(3).strip()
        ):
            opener, pending = None, []
        index += 1
    return sorted(kept + pending)


def scan_surface(scanner: Scanner, place: str, text: object) -> list[Finding]:
    """Scan a title, a body or a comment, skipping quoted attribution in closed fences.

    Raises:
        EventError: the value is neither text nor absent.
    """
    if text is None or text == "":
        return []
    if not isinstance(text, str):
        raise EventError(f"{place} is not text")
    whole = scanner.scan_text(text, place)
    kept = unfenced_lines(text)
    all_lines = text.split("\n")
    if len(kept) == len(all_lines):
        return whole
    starts = [0]
    for line in all_lines:
        starts.append(starts[-1] + len(line) + 1)
    findings = [finding for finding in whole if finding.family != ATTRIBUTION_FAMILY]
    for finding in scanner.scan_text("\n".join(line for _, line in kept), place):
        if finding.family == ATTRIBUTION_FAMILY:
            number = kept[min(finding.line, len(kept)) - 1][0]
            offset = starts[number - 1] + finding.column - 1
            findings.append(replace(finding, line=number, offset=offset))
    return sorted(findings, key=lambda finding: (finding.offset, finding.rule_id))


def _table(payload: dict[str, Any], key: str) -> dict[str, Any]:
    value = payload.get(key)
    if not isinstance(value, dict):
        raise EventError(f"the event has no {key} object")
    return value


def _commit_of(table: dict[str, Any], side: str) -> str:
    value = table.get(side)
    found = value.get("sha") if isinstance(value, dict) else None
    if not isinstance(found, str) or is_missing(found):
        raise EventError(f"the event names no {side} commit")
    return found


def _link(table: dict[str, Any]) -> str | None:
    value = table.get("html_url")
    return value if isinstance(value, str) and _LINK.fullmatch(value) else None


def _pushed_messages(payload: dict[str, Any], repo: Path) -> list[tuple[str, str]]:
    """Return the (commit id, message) pairs of a push event.

    A push with a base git still holds is read from git, from the base to the head. A
    push with no base (a new branch or tag) or a forced push has no range to read, so its
    messages come from the event's own list of the commits that are new to the repository.
    """
    after = payload.get("after")
    if not isinstance(after, str) or is_missing(after):
        raise EventError("the event names no head commit")
    before = payload.get("before")
    if isinstance(before, str) and not is_missing(before) and payload.get("forced") is not True:
        return commit_messages(repo, resolve_range(repo, before, after))
    listed = payload.get("commits")
    if not isinstance(listed, list):
        raise EventError("the event has no commits list")
    messages: list[tuple[str, str]] = []
    for commit in listed:
        if not isinstance(commit, dict):
            raise EventError("an entry of the commits list is not an object")
        if commit.get("distinct") is False:
            continue
        commit_id, message = commit.get("id"), commit.get("message")
        if not isinstance(commit_id, str) or not _COMMIT_ID.fullmatch(commit_id):
            raise EventError("an entry of the commits list has no commit id")
        if not isinstance(message, str):
            raise EventError("an entry of the commits list has no message")
        messages.append((commit_id, message))
    return messages


def check_event(
    scanner: Scanner, event_name: str, payload: dict[str, Any], repo: Path
) -> EventResult:
    """Judge the text one event published.

    Args:
        scanner: the rules to apply.
        event_name: the name of the event, as ``GITHUB_EVENT_NAME`` gives it.
        payload: the event, as read by ``read_event``.
        repo: the repository checkout, read for the commit messages of a pull request
            or a push. Comment, review and issue events never read it.

    Raises:
        EventError: the event is not one of ``EVENTS`` or lacks a part it must have.
        GuardlineError: the commit range cannot be resolved or read.
    """
    surfaces: list[tuple[str, object]] = []
    messages: list[tuple[str, str]] = []
    link: str | None = None
    if event_name == "pull_request":
        pull_request = _table(payload, "pull_request")
        surfaces = [
            ("pull_request.title", pull_request.get("title")),
            ("pull_request.body", pull_request.get("body")),
        ]
        commits = resolve_range(
            repo, _commit_of(pull_request, "base"), _commit_of(pull_request, "head")
        )
        messages = commit_messages(repo, commits)
    elif event_name == "push":
        if payload.get("deleted") is not True:
            messages = _pushed_messages(payload, repo)
    elif event_name == "issues":
        issue = _table(payload, "issue")
        surfaces = [("issue.title", issue.get("title")), ("issue.body", issue.get("body"))]
        link = _link(issue)
    elif event_name in COMMENT_EVENTS:
        key = "review" if event_name == "pull_request_review" else "comment"
        table = _table(payload, key)
        surfaces = [(f"{event_name}.body", table.get("body"))]
        link = _link(table)
    else:
        known = ", ".join(EVENTS)
        raise EventError(f"this event is not one guardline checks (it checks {known})")
    findings: list[Finding] = []
    for place, text in surfaces:
        findings.extend(scan_surface(scanner, place, text))
    message_findings = scan_messages(scanner, messages)
    places = [place for place, _ in surfaces]
    places.extend(commit_label(commit_id) for commit_id, _ in messages)
    return EventResult((*findings, *message_findings), tuple(places), link)
