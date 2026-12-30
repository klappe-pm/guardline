"""Find and read the message files a publishing command names.

``git commit -F notes.txt`` and ``gh pr create --body-file body.md`` publish text that
is not in the command line. This module finds the file arguments of such commands and
reads each file safely, so the scanner can judge the text the command would publish.

Nothing here runs a command or expands a variable. A path the module cannot work out,
and a file it cannot read safely, is reported as a problem for the caller to deny:
an unread message file is never treated as clean.
"""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from guardline.fileio import MAX_FILE_BYTES, FileRefused, read_small_file
from guardline.shell import SimpleCommand

MAX_BODY_FILES = 8
"""Most message files read for one command."""

MAX_BODY_FILE_BYTES = MAX_FILE_BYTES
"""Largest message file read, in bytes."""

MAX_LABEL_CHARS = 200
"""Longest path shown in a finding."""

STDIN = "-"

_GIT_BINARY = "git-"
_GIT_GLOBAL_VALUE = frozenset({"-c", "--git-dir", "--work-tree", "--namespace"})
_GIT_FILE_COMMANDS = frozenset({"commit", "tag", "notes", "merge", "commit-tree"})
# Options whose next word is a value, for each subcommand. Only options that always take
# a separate value are listed: a wrong entry could swallow a -F, a missing one cannot.
_GIT_VALUE = {
    "commit": frozenset(
        {"-m", "--message", "-C", "--reuse-message", "-c", "--reedit-message", "-t"}
        | {"--template", "--author", "--date", "--cleanup", "--fixup", "--squash", "--trailer"}
    ),
    "tag": frozenset({"-m", "--message", "-u", "--local-user", "--cleanup"}),
    "notes": frozenset(
        {"-m", "--message", "-C", "--reuse-message", "-c", "--reedit-message", "--ref"}
    ),
    "merge": frozenset(
        {"-m", "--message", "-s", "--strategy", "-X", "--strategy-option", "--cleanup"}
    ),
    "commit-tree": frozenset({"-m", "-p"}),
}
# Short options whose value may be attached and is never a separate word.
_GIT_ATTACHED = {"commit": "Su", "commit-tree": "S", "merge": "S", "tag": "", "notes": ""}
# git accepts any prefix of a long option that names one option only.
_GIT_FILE_LONG = frozenset({"--fi", "--fil", "--file"})

_GH_TEXT_COMMANDS = frozenset({"pr", "issue", "release"})
_GH_FILE_LONG = frozenset({"--body-file", "--notes-file"})
# The same rule as for git: only options that take a value in every verb.
_GH_VALUE = frozenset(
    {"-b", "--body", "-t", "--title", "--subject", "-n", "--notes", "-R", "--repo", "-B"}
    | {"--base", "-H", "--head", "-l", "--label", "--milestone", "--assignee", "--reviewer"}
    | {"--project", "--template", "--target"}
)
_GH_API_VALUE = frozenset(
    {"-X", "--method", "-H", "--header", "-q", "--jq", "-t", "--template", "-f"}
    | {"--raw-field", "-p", "--preview", "--hostname", "--cache"}
)
_GH_API_FIELD = frozenset({"-F", "--field"})
_MESSAGE_KEYS = frozenset(
    {"content", "body", "commit_message", "message", "title", "description", "text"}
)

_DIRECTORY_COMMANDS = frozenset({"cd", "pushd"})
_UNKNOWN_DIRECTORY_COMMANDS = frozenset({"popd"})
# Programs that write the files they are given, so the file a later command publishes is
# not the file that was judged.
_WRITERS = frozenset(
    {"tee", "cp", "mv", "rm", "touch", "sed", "dd", "install", "ln", "truncate", "rsync"}
    | {"curl", "wget", "patch", "tar", "unzip", "perl", "python", "python3", "node"}
)
_RUN_TIME_CHARACTERS = frozenset("$`*?")
_SPECIAL_ROOTS = ("/dev/", "/proc/")

REASON_STDIN = "it is standard input, which the command line does not show"
REASON_RUN_TIME = "its path is worked out when the command runs"
REASON_DIRECTORY = "the folder the command runs in is worked out when the command runs"
REASON_MISSING = "it does not exist or cannot be opened"
REASON_SPECIAL = "it is a device or a process file"
REASON_WRITTEN = "the same command also writes it, so its text at run time is not known"
REASON_COUNT = f"the command names more than {MAX_BODY_FILES} message files"


@dataclass(frozen=True)
class BodyFile:
    """One message file a publishing command names.

    Attributes:
        argument: the path as the command wrote it, ``-`` for standard input.
        kind: ``text`` for a message file, ``json`` for a request body.
        attribution: whether the text is a message, so attribution rules apply.
        command: the command that names the file.
        paths: the absolute paths the argument can mean, most likely first. Empty when
            the path cannot be worked out.
        problem: why the file cannot be read, or None.
    """

    argument: str
    kind: str
    attribution: bool
    command: SimpleCommand
    paths: tuple[str, ...] = ()
    problem: str | None = None


def path_label(path: str) -> str:
    """Return a path made safe to print: one line, printable, of bounded length."""
    shown = "".join(ch if ch.isprintable() else "?" for ch in path)
    return shown if len(shown) <= MAX_LABEL_CHARS else shown[: MAX_LABEL_CHARS - 3] + "..."


def _run_time(word: str) -> bool:
    return any(ch in _RUN_TIME_CHARACTERS for ch in word)


def _join(base: str | None, word: str) -> str | None:
    """Resolve ``word`` against ``base``. None when the result cannot be known."""
    if not word or _run_time(word):
        return None
    if word == "~" or word.startswith("~/"):
        word = os.path.expanduser(word)
    elif word.startswith("~"):
        return None
    if os.path.isabs(word):
        return os.path.normpath(word)
    if base is None:
        return None
    return os.path.normpath(os.path.join(base, word))


def _short_cluster(
    word: str, following: str | None, value_letters: frozenset[str], attached: str
) -> tuple[str | None, bool]:
    """Read a short option word such as ``-aF``.

    Returns (file, takes_next): the file an ``F`` in the word names, and whether the
    next word belongs to this one as a value.
    """
    letters = word[1:]
    for index, letter in enumerate(letters):
        rest = letters[index + 1 :]
        if letter == "F":
            return (rest, False) if rest else (following, True)
        if letter in attached:
            return None, False
        if letter in value_letters:
            return None, not rest
    return None, False


def _git_files(args: Sequence[str], base: str | None) -> tuple[list[str], str | None]:
    """Return the message file arguments of a git command and the folder git runs in."""
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "-C" and index + 1 < len(args):
            base = _join(base, args[index + 1])
            index += 2
        elif arg in _GIT_GLOBAL_VALUE:
            index += 2
        elif arg.startswith("-"):
            index += 1
        else:
            break
    if index >= len(args) or args[index] not in _GIT_FILE_COMMANDS:
        return [], base
    return _git_command_files(args[index], args[index + 1 :]), base


def _git_command_files(subcommand: str, rest: Sequence[str]) -> list[str]:
    values = _GIT_VALUE[subcommand]
    letters = frozenset(option[1] for option in values if len(option) == 2)
    found: list[str] = []
    index = 0
    while index < len(rest):
        word = rest[index]
        following = rest[index + 1] if index + 1 < len(rest) else None
        index += 1
        if word == "--":
            break
        name, equals, attached = word.partition("=")
        if name in _GIT_FILE_LONG:
            found.append(attached if equals else (following or ""))
            index += 0 if equals else 1
        elif word in values:
            index += 1
        elif word.startswith("-") and not word.startswith("--") and len(word) > 1:
            file, takes_next = _short_cluster(word, following, letters, _GIT_ATTACHED[subcommand])
            if file is not None:
                found.append(file)
            index += 1 if takes_next else 0
    return found


def _gh_files(args: Sequence[str]) -> list[tuple[str, str, bool]]:
    """Return (argument, kind, attribution) for each file a gh command reads a body from."""
    if not args or args[0] not in _GH_TEXT_COMMANDS:
        return []
    letters = frozenset(option[1] for option in _GH_VALUE if len(option) == 2)
    found: list[tuple[str, str, bool]] = []
    rest = args[1:]
    index = 0
    while index < len(rest):
        word = rest[index]
        following = rest[index + 1] if index + 1 < len(rest) else None
        index += 1
        if word == "--":
            break
        name, equals, attached = word.partition("=")
        if name in _GH_FILE_LONG:
            found.append((attached if equals else (following or ""), "text", True))
            index += 0 if equals else 1
        elif word in _GH_VALUE:
            index += 1
        elif word.startswith("-") and not word.startswith("--") and len(word) > 1:
            file, takes_next = _short_cluster(word, following, letters, "")
            if file is not None:
                found.append((file.removeprefix("="), "text", True))
            index += 1 if takes_next else 0
    return found


def _gh_api_files(rest: Sequence[str]) -> list[tuple[str, str, bool]]:
    found: list[tuple[str, str, bool]] = []
    index = 0
    while index < len(rest):
        word = rest[index]
        following = rest[index + 1] if index + 1 < len(rest) else None
        index += 1
        name, equals, attached = word.partition("=")
        field: str | None = None
        if name == "--input":
            found.append((attached if equals else (following or ""), "json", True))
            index += 0 if equals else 1
        elif word in _GH_API_FIELD:
            field = following or ""
            index += 1
        elif name == "--field" and equals:
            field = attached
        elif word.startswith("-F") and len(word) > 2:
            field = word[2:].removeprefix("=")
        elif word in _GH_API_VALUE:
            index += 1
        if field is not None:
            key, _, value = field.partition("=")
            if value.startswith("@"):
                found.append((value[1:], "text", key.strip().lower() in _MESSAGE_KEYS))
    return found


def _written(commands: Sequence[SimpleCommand], base_for: Callable[[int], str | None]) -> set[str]:
    """Return the absolute paths the commands write: redirect targets and writer arguments."""
    written: set[str] = set()
    for index, simple in enumerate(commands):
        redirects = Counter(simple.words) - Counter([simple.program, *simple.args])
        words = list(redirects.elements())
        if simple.program in _WRITERS:
            words.extend(arg for arg in simple.args if not arg.startswith("-"))
        for word in words:
            path = _join(base_for(index), word)
            if path is not None:
                written.add(path)
    return written


def find_body_files(
    commands: Sequence[SimpleCommand],
    cwd: str,
    is_authoring: Callable[[SimpleCommand], bool],
) -> list[BodyFile]:
    """Return the message files the publishing commands in ``commands`` name.

    ``cd`` and ``pushd`` earlier in the command move the folder a later relative path
    is read from. Because a subshell or a substitution can end that move, a relative
    path is tried in the moved folder first and in ``cwd`` second.

    Args:
        commands: the simple commands of one command string, in order.
        cwd: the folder the command starts in.
        is_authoring: says whether a command publishes a message. A ``gh api`` call
            that reads a field or its body from a file is always counted.
    """
    start = os.path.normpath(cwd)
    bases: list[str | None] = []
    current: str | None = start
    for simple in commands:
        bases.append(current)
        if simple.program in _DIRECTORY_COMMANDS:
            targets = [arg for arg in simple.args if not arg.startswith("-") or arg == "-"]
            known = len(targets) == 1 and targets[0] != "-"
            current = _join(current, targets[0]) if known else None
        elif simple.program in _UNKNOWN_DIRECTORY_COMMANDS:
            current = None
    written = _written(commands, lambda index: bases[index])
    found: list[BodyFile] = []
    for index, simple in enumerate(commands):
        base = bases[index]
        if simple.program == "gh" and simple.args[:1] == ("api",):
            # A request that reads a field or its body from a file sends that file,
            # whatever form the option is written in.
            named = _gh_api_files(simple.args[1:])
        elif not is_authoring(simple):
            continue
        elif simple.program == "gh":
            named = _gh_files(simple.args)
        elif simple.program == "git":
            files, base = _git_files(simple.args, base)
            named = [(file, "text", True) for file in files]
        elif simple.program.startswith(_GIT_BINARY):
            subcommand = simple.program[len(_GIT_BINARY) :]
            files = (
                _git_command_files(subcommand, simple.args)
                if subcommand in _GIT_FILE_COMMANDS
                else []
            )
            named = [(file, "text", True) for file in files]
        else:
            named = []
        moved = base != start
        for argument, kind, attribution in named:
            found.append(_resolve(argument, kind, attribution, simple, base, start, moved, written))
    return found


def _resolve(
    argument: str,
    kind: str,
    attribution: bool,
    simple: SimpleCommand,
    base: str | None,
    start: str,
    moved: bool,
    written: set[str],
) -> BodyFile:
    def result(paths: tuple[str, ...] = (), problem: str | None = None) -> BodyFile:
        return BodyFile(argument, kind, attribution, simple, paths, problem)

    if argument == STDIN:
        return result(problem=REASON_STDIN)
    if not argument or _run_time(argument) or (argument.startswith("~") and argument[1:2] != "/"):
        return result(problem=REASON_RUN_TIME)
    first = _join(base, argument)
    if first is None:
        return result(problem=REASON_DIRECTORY)
    paths = [first]
    second = _join(start, argument)
    if moved and second is not None and second != first:
        paths.append(second)
    if any(path.startswith(root) for path in paths for root in _SPECIAL_ROOTS):
        return result(tuple(paths), REASON_SPECIAL)
    if any(path in written for path in paths):
        return result(tuple(paths), REASON_WRITTEN)
    return result(tuple(paths))


def read_body_file(path: str, limit: int = MAX_BODY_FILE_BYTES) -> str:
    """Return the text of a message file.

    The file must be a regular file of at most ``limit`` bytes. A symbolic link as the
    last part of the path is refused, and so is a FIFO or a device, without blocking.
    Bytes that are not UTF-8 are replaced, and NUL characters are dropped.

    Raises:
        FileRefused: the file cannot be read safely. The message says why and never
            holds content.
    """
    try:
        data = read_small_file(path, limit, follow=False)
    except FileRefused as refusal:
        raise FileRefused(f"it is {refusal}") from None
    except (OSError, ValueError):
        raise FileRefused(REASON_MISSING) from None
    return data.decode("utf-8", errors="replace").replace("\x00", "")


__all__ = [
    "MAX_BODY_FILES",
    "MAX_BODY_FILE_BYTES",
    "REASON_COUNT",
    "REASON_DIRECTORY",
    "REASON_MISSING",
    "REASON_RUN_TIME",
    "REASON_SPECIAL",
    "REASON_STDIN",
    "REASON_WRITTEN",
    "BodyFile",
    "find_body_files",
    "path_label",
    "read_body_file",
]
