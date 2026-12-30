"""The scanner: one place where text, shell commands and tool payloads are judged.

Every entry point (the agent hook, the pre-commit hook, the command line scan)
goes through ``Scanner``, so the same input gets the same verdict from all of them.
A finding carries the rule id, the family and a position. It never carries the
matched text.
"""

from __future__ import annotations

import bisect
import fnmatch
import json
import os
import re
import shlex
from collections.abc import Callable, Iterable, Sequence
from typing import Any

from guardline.bodyfiles import (
    MAX_BODY_FILES,
    REASON_COUNT,
    REASON_STDIN,
    BodyFile,
    find_body_files,
    path_label,
    read_body_file,
)
from guardline.fileio import FileRefused
from guardline.model import ENGINE_FAMILY, Finding, Rule
from guardline.rules import builtin_rules
from guardline.shell import (
    ShellParse,
    SimpleCommand,
    decode_escapes,
    normalise_path,
    parse_shell,
)

DEFAULT_MAX_TEXT_CHARS = 1024 * 1024
"""Longest text one scan accepts, in characters."""

DEFAULT_MAX_COMMAND_CHARS = 64 * 1024
"""Longest shell command one scan accepts, in characters."""

MAX_FINDINGS = 1000
"""Most findings one scan returns before it reports truncation."""

TOO_LARGE_RULE = "guardline-input-too-large"
TRUNCATED_RULE = "guardline-findings-truncated"
TOO_COMPLEX_RULE = "guardline-command-too-complex"
CONFIG_EDIT_RULE = "guardline-config-edit"
FILE_SKIPPED_RULE = "guardline-file-skipped"
BODY_FILE_RULE = "guardline-body-file-unread"

ATTRIBUTION_FAMILY = "attribution"
PRIVATE_NAMES_FAMILY = "private-names"

# A word is all letters or all digits: a mixed word such as v4lue has a token trait.
_REFERENCE_WORD = r"(?:[a-z]+|[0-9]+)(?:-(?:[a-z]+|[0-9]+))*"
# Value shape alone cannot separate a copy key from a dotted passphrase, so a copy
# reference also needs an exact attribute name and a known copy namespace.
_COPY_REFERENCE = re.compile(
    rf"""(key|Key)=(["'])(?:pages|global)(?:\.{_REFERENCE_WORD}){{1,8}}\2"""
)
_COPY_PROPERTY_REFERENCE = re.compile(
    rf"""key(["'])[ \t]*:[ \t]*(["'])(?:pages|global)(?:\.{_REFERENCE_WORD}){{1,8}}\2"""
)
# A piece key of the payload-cms content contract: dotted words, each all letters or all
# digits (hyphens may join them), at least two and at most twelve. It is allowed only as
# the value of a JSON property named exactly "key" in a content file (see below).
_CONTENT_PIECE_KEY = re.compile(
    rf"""key"[ \t]*:[ \t]*"{_REFERENCE_WORD}(?:\.{_REFERENCE_WORD}){{1,11}}\""""
)
_CSS_VARIABLE_REFERENCE = re.compile(rf"""token["']?[ \t]*:[ \t]*(["'])--{_REFERENCE_WORD}\1""")
_COPY_ATTRIBUTE_PREFIXES = {"data-copy-": "key", "title": "Key", "text": "Key"}

_FENCE_OPEN = re.compile(r" {0,3}(`{3,}|~{3,})[^\n]*")
_FENCE_CLOSE = re.compile(r" {0,3}(`{3,}|~{3,})[ \t]*")

_GIT_AUTHORING = frozenset(
    {"commit", "tag", "notes", "merge", "commit-tree", "revert", "cherry-pick"}
)
_GIT_GLOBAL_VALUE = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace"})
_GH_READ_VERBS = frozenset(
    {"list", "ls", "view", "status", "diff", "checks", "checkout", "download"}
)
_GH_TEXT_COMMANDS = frozenset({"pr", "issue", "release", "gist"})
_GH_API_BODY_FLAGS = frozenset({"-f", "-F", "--field", "--raw-field", "--input"})
_GLAB_COMMANDS = frozenset({"mr", "issue", "release"})

_MESSAGE_FIELDS = (
    "content",
    "new_string",
    "new_source",
    "body",
    "commit_message",
    "message",
    "title",
    "description",
    "text",
)
_COMMAND_FIELDS = ("command", "cmd")
_LOCAL_TOOLS = frozenset({"TodoWrite"})
_EDIT_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
_COMMAND_KEYS = frozenset(_COMMAND_FIELDS)
_MESSAGE_KEYS = frozenset(_MESSAGE_FIELDS)
_KNOWN_KEYS = _COMMAND_KEYS | _MESSAGE_KEYS | {"edits", "file_path", "old_string"}
_OWN_RUNNERS = re.compile(r"guardline|uvx|uv|pipx|python[0-9.]*")
_OWN_CHANGES = {
    "config": frozenset({"set", "unset", "add", "remove"}),
    "rules": frozenset({"on", "off"}),
}
_OWN_WRITERS = frozenset({"init", "ui"})
MAX_PAYLOAD_DEPTH = 16
"""Deepest nesting of a tool input that is walked."""
MAX_PAYLOAD_LEAVES = 2000
"""Most strings of a tool input that are judged, dictionary keys not counted."""
MAX_PAYLOAD_KEYS = 2000
"""Most dictionary keys of a tool input that are judged."""
_GIT_BINARY = "git-"


def _changes_own_settings(simple: SimpleCommand) -> bool:
    """Whether a command is guardline itself, asked to change its own configuration."""
    if not _OWN_RUNNERS.fullmatch(simple.program):
        return False
    calls = [simple.args] if simple.program == "guardline" else []
    for index, word in enumerate(simple.args):
        # ``uvx guardline@1.1.0 ui``, ``python -m guardline init`` and the like.
        if re.split(r"[=@]", os.path.basename(word))[0].lower() == "guardline":
            calls.append(simple.args[index + 1 :])
    return any(
        args and (args[0] in _OWN_WRITERS or _OWN_CHANGES.get(args[0], frozenset()) & {*args[1:]})
        for args in calls
    )


def _is_public_reference(text: str, start: int, matched: str) -> bool:
    """Whether a generic assignment names a public copy key or CSS variable."""
    if _CSS_VARIABLE_REFERENCE.fullmatch(matched):
        return start == 0 or not (text[start - 1].isalnum() or text[start - 1] in "_-")
    copy_property = _COPY_PROPERTY_REFERENCE.fullmatch(matched)
    if copy_property is not None:
        name = copy_property.group(1) + "data-copy-"
        boundary = start - len(name)
        if boundary < 0 or not text.startswith(name, boundary):
            return False
        return boundary == 0 or text[boundary - 1].isspace() or text[boundary - 1] in "{,"
    copy = _COPY_REFERENCE.fullmatch(matched)
    if copy is None:
        return False
    for prefix, name in _COPY_ATTRIBUTE_PREFIXES.items():
        boundary = start - len(prefix)
        if copy.group(1) == name and boundary >= 0 and text.startswith(prefix, boundary):
            return boundary == 0 or text[boundary - 1].isspace()
    return False


def _is_content_piece_key(text: str, start: int, matched: str, source: str) -> bool:
    """Whether a generic assignment is a piece key in a payload-cms content file.

    Three things must all hold. The file is a ``.json`` file directly inside a folder
    named ``content``, as the content contract places a product's copy. The name is a
    JSON property spelled exactly ``"key"``, so ``"api_key"`` or ``"KEY"`` still fire.
    The value is dotted lower case words or numbers (``benefits.win.how.1.title``), so
    a value with capitals, a mixed word, ``_``, ``/``, ``+`` or ``=`` still fires.
    """
    parts = [part for part in source.replace("\\", "/").split("/") if part]
    if len(parts) < 2 or parts[-2] != "content" or not parts[-1].endswith(".json"):
        return False
    if not _CONTENT_PIECE_KEY.fullmatch(matched):
        return False
    if start < 1 or text[start - 1] != '"':
        return False
    return start == 1 or text[start - 2].isspace() or text[start - 2] in "{,"


class _Lines:
    """Map a character offset to a one based line and column."""

    def __init__(self, text: str) -> None:
        self._starts = [0]
        for match in re.finditer("\n", text):
            self._starts.append(match.end())

    def locate(self, offset: int) -> tuple[int, int]:
        index = bisect.bisect_right(self._starts, offset) - 1
        return index + 1, offset - self._starts[index] + 1


def fenced_ranges(text: str) -> list[tuple[int, int]]:
    """Return the character ranges of the content inside closed fenced code blocks.

    A fence is three or more backticks or tildes at the start of a line, indented
    at most three spaces. A block closes on a fence of the same character that is
    at least as long and has no info string. A block that never closes is not
    fenced, so an unterminated fence exempts nothing.
    """
    ranges: list[tuple[int, int]] = []
    position = 0
    opened: tuple[str, int, int] | None = None
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        if opened is None:
            match = _FENCE_OPEN.fullmatch(body)
            if match and not (match.group(1)[0] == "`" and "`" in body[match.end(1) :]):
                opened = (match.group(1)[0], len(match.group(1)), position + len(line))
        else:
            close = _FENCE_CLOSE.fullmatch(body)
            if close and close.group(1)[0] == opened[0] and len(close.group(1)) >= opened[1]:
                ranges.append((opened[2], position))
                opened = None
        position += len(line)
    return ranges


def _in_ranges(offset: int, ranges: Sequence[tuple[int, int]]) -> bool:
    return any(start <= offset < end for start, end in ranges)


def strip_value_options(args: Sequence[str], value_options: frozenset[str]) -> list[str]:
    """Drop the value word that follows each value taking option.

    The option word itself is kept, so a cluster such as ``-Eo`` is still seen.
    """
    kept: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        kept.append(arg)
        if arg.startswith("-") and len(arg) > 1:
            ends_with_value = not arg.startswith("--") and ("-" + arg[-1]) in value_options
            if arg in value_options or ends_with_value:
                i += 2
                continue
        i += 1
    return kept


def _git_subcommand(args: Sequence[str]) -> str:
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in _GIT_GLOBAL_VALUE:
            i += 2
        elif arg.startswith("-"):
            i += 1
        else:
            return arg
    return ""


def is_authoring_command(command: SimpleCommand) -> bool:
    """Return True when a command publishes a message, such as a commit or a pull request body."""
    program, args = command.program, command.args
    if program == "git":
        return _git_subcommand(args) in _GIT_AUTHORING
    if program.startswith(_GIT_BINARY):
        return program[len(_GIT_BINARY) :] in _GIT_AUTHORING
    if program == "gh" and args:
        if args[0] in _GH_TEXT_COMMANDS:
            return len(args) > 1 and args[1] not in _GH_READ_VERBS
        if args[0] == "api":
            method = ""
            for i, arg in enumerate(args):
                if arg in ("-X", "--method") and i + 1 < len(args):
                    method = args[i + 1].upper()
            return any(arg in _GH_API_BODY_FLAGS for arg in args) or method not in ("", "GET")
    if program == "glab" and args and args[0] in _GLAB_COMMANDS:
        return len(args) > 1 and args[1] not in _GH_READ_VERBS
    return False


class _TooBig(Exception):
    """A tool input has more nesting or values than the walker allows."""


def _all(_rule: Rule) -> bool:
    return True


def _not_attribution(rule: Rule) -> bool:
    return rule.family != ATTRIBUTION_FAMILY


def _only_attribution(rule: Rule) -> bool:
    return rule.family == ATTRIBUTION_FAMILY


def _path_matches(path: str, patterns: Sequence[str]) -> bool:
    """Whether a path matches a glob: as a whole, by its file name, or from any folder down."""
    posix = path.replace("\\", "/")
    name = posix.rsplit("/", 1)[-1]
    return any(
        fnmatch.fnmatch(posix, pattern)
        or fnmatch.fnmatch(name, pattern)
        or fnmatch.fnmatch(posix, "*/" + pattern)
        for pattern in patterns
    )


def _word_candidates(word: str) -> Iterable[str]:
    """Yield a word, its normalised path, and the value of a ``name=value`` word likewise."""
    yield word
    normal = normalise_path(word)
    if normal != word:
        yield normal
    if "=" in word:
        value = word.split("=", 1)[1]
        yield value
        yield normalise_path(value)


SESSION_LINK_RULE = "attribution-session-permalink"
_SESSION_LINK_LINE = re.compile(r'session-link:[ \t]*(["\']?)https://[^\s"\']+\1[ \t]*\r?')
_SESSION_LINK_FOLDERS = frozenset({"docs", "local"})


def _session_link_field(text: str, start: int, source: str) -> bool:
    """Return True when a match at ``start`` is the whole value of a ``session-link:`` key.

    The key must begin its line, the value must be one quoted or bare https link, and
    nothing else may share the line. When ``source`` names a file (it contains a path
    separator or ends in a Markdown suffix), the file must be Markdown inside a ``docs``
    or ``local`` folder; a payload key such as ``tool_input.content`` names no file.
    """
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", start)
    line = text[line_start : line_end if line_end != -1 else len(text)]
    if not _SESSION_LINK_LINE.fullmatch(line):
        return False
    normalized = source.replace("\\", "/")
    names_file = "/" in normalized or normalized.lower().endswith((".md", ".mdx"))
    if not names_file:
        return True
    parts = [part for part in normalized.split("/") if part]
    return (
        bool(parts)
        and parts[-1].lower().endswith((".md", ".mdx"))
        and any(part in _SESSION_LINK_FOLDERS for part in parts[:-1])
    )


class Scanner:
    """Apply a set of rules to text, shell commands and tool payloads.

    Args:
        rules: the rules to apply. Defaults to the built-in rules.
        allow_fenced_attribution: when True, attribution findings inside a closed
            fenced code block are dropped. This is an explicit switch for quoting a
            third party's text. It is off by default and has no configuration key.
        allow_session_link_field: when True, a session link is allowed as the whole
            value of a ``session-link:`` key line in authored text, for projects whose
            documents record the session that produced them. When the text comes from
            a known file, the file must be Markdown inside a ``docs`` or ``local``
            folder. Shell commands and commit messages never qualify. Off by default.
        max_text_chars: longest text accepted. Longer text yields a single
            ``guardline-input-too-large`` finding instead of being scanned.
        max_command_chars: longest shell command accepted, with the same result.
        families: when given, only rules of these families run.
        allow_config_edit: when False (the default), ``scan_payload`` reports a
            Write, Edit or MultiEdit that targets a guardline configuration file.
        protected_paths: extra files (the hook's own ``--config`` and rule files)
            that ``scan_payload`` also protects from edits.
        read_body_files: when True (the default), a message file that a publishing
            command names, such as ``git commit -F FILE`` or ``gh pr create --body-file
            FILE``, is read and judged, and a file that cannot be read safely is a
            ``guardline-body-file-unread`` finding. It applies where the folder the
            command runs in is known: in ``scan_payload``, and in ``scan_command`` when
            ``cwd`` is given.
        private_names_allow: glob patterns of file paths where rules of the
            ``private-names`` family do not report.
    """

    def __init__(
        self,
        rules: Sequence[Rule] | None = None,
        *,
        allow_fenced_attribution: bool = False,
        allow_session_link_field: bool = False,
        max_text_chars: int = DEFAULT_MAX_TEXT_CHARS,
        max_command_chars: int = DEFAULT_MAX_COMMAND_CHARS,
        families: Iterable[str] | None = None,
        allow_config_edit: bool = False,
        protected_paths: Iterable[str] = (),
        read_body_files: bool = True,
        private_names_allow: Iterable[str] = (),
    ) -> None:
        chosen = tuple(rules) if rules is not None else builtin_rules()
        wanted = frozenset(families) if families is not None else None
        self.rules = tuple(rule for rule in chosen if wanted is None or rule.family in wanted)
        self.allow_fenced_attribution = allow_fenced_attribution
        self.allow_session_link_field = allow_session_link_field
        self.max_text_chars = max_text_chars
        self.max_command_chars = max_command_chars
        self.allow_config_edit = allow_config_edit
        self.read_body_files = read_body_files
        self.private_names_allow = tuple(private_names_allow)
        self._protected = frozenset(os.path.realpath(path) for path in protected_paths)
        self._text_rules = tuple(rule for rule in self.rules if rule.scope == "text")
        self._command_rules = tuple(rule for rule in self.rules if rule.scope != "text")

    # text -------------------------------------------------------------

    def _text_matches(
        self, text: str, include: Callable[[Rule], bool], field_source: str | None = None
    ) -> list[tuple[Rule, int]]:
        fenced = (
            fenced_ranges(text)
            if self.allow_fenced_attribution
            and any(rule.family == ATTRIBUTION_FAMILY for rule in self._text_rules)
            else []
        )
        found: list[tuple[Rule, int]] = []
        for rule in self._text_rules:
            if not include(rule):
                continue
            for match in rule.regex.finditer(text):
                if (
                    rule.unless_regex is not None
                    and rule.unless_regex.search(match.group(0))
                    and (
                        rule.id != "token-generic-assignment"
                        or not match.group(0).upper().startswith(("PASSWORD", "SECRET"))
                        or re.match(r"(?i)^secret[ \t]*:[ \t]*//", match.group(0))
                    )
                ):
                    continue
                if rule.id == "token-generic-assignment" and _is_public_reference(
                    text, match.start(), match.group(0)
                ):
                    continue
                if (
                    rule.id == "token-generic-assignment"
                    and field_source is not None
                    and _is_content_piece_key(text, match.start(), match.group(0), field_source)
                ):
                    continue
                if rule.family == ATTRIBUTION_FAMILY and _in_ranges(match.start(), fenced):
                    continue
                if (
                    field_source is not None
                    and self.allow_session_link_field
                    and rule.id == SESSION_LINK_RULE
                    and _session_link_field(text, match.start(), field_source)
                ):
                    continue
                found.append((rule, match.start()))
                if len(found) > MAX_FINDINGS:
                    return found
        return found

    def _finding(self, rule: Rule, source: str, lines: _Lines, offset: int) -> Finding:
        line, column = lines.locate(offset)
        return Finding(rule.id, rule.family, rule.description, source, offset, line, column)

    def _engine_finding(self, rule_id: str, description: str, source: str) -> Finding:
        return Finding(rule_id, ENGINE_FAMILY, description, source, 0, 1, 1)

    def oversize_finding(self, source: str) -> Finding:
        """Return the finding that stands for an input too large to scan."""
        return self._too_large(source, self.max_text_chars)

    def skipped_finding(self, source: str) -> Finding:
        """Return the finding that stands for a file that could not be scanned."""
        return self._engine_finding(
            FILE_SKIPPED_RULE,
            "The file was not scanned: it is a symbolic link or not a regular file.",
            source,
        )

    def _too_large(self, source: str, limit: int) -> Finding:
        return self._engine_finding(
            TOO_LARGE_RULE,
            f"The input is longer than {limit} characters and was not scanned.",
            source,
        )

    def _finish(
        self, findings: list[Finding], source: str, *, truncated: bool = False
    ) -> list[Finding]:
        unique = {(f.rule_id, f.offset, f.source): f for f in findings}
        ordered = sorted(unique.values(), key=lambda f: (f.source, f.offset, f.rule_id))
        if truncated or len(ordered) > MAX_FINDINGS:
            ordered = ordered[:MAX_FINDINGS]
            ordered.append(
                self._engine_finding(
                    TRUNCATED_RULE,
                    "The findings limit was reached; the scan may be incomplete.",
                    source,
                )
            )
        return ordered

    def scan_text(
        self, text: str, source: str = "<text>", *, include_attribution: bool = True
    ) -> list[Finding]:
        """Scan authored text with every text scope rule.

        NUL characters are removed first, so they cannot split a match.

        Args:
            text: the text to judge.
            source: a label for findings, usually a file path.
            include_attribution: when False the attribution family is skipped.

        Returns:
            Findings ordered by position. Empty means clean.
        """
        return self._judge_text(text, source, include_attribution, source)

    def _include(self, attribution: bool, path: str | None) -> Callable[[Rule], bool]:
        """Return the rule filter for one text: its families, less any its path allows."""
        include = _all if attribution else _not_attribution
        if path is None or not self.private_names_allow:
            return include
        if not _path_matches(path, self.private_names_allow):
            return include
        return lambda rule: rule.family != PRIVATE_NAMES_FAMILY and include(rule)

    def _judge_text(
        self, text: str, source: str, include_attribution: bool, path: str | None
    ) -> list[Finding]:
        if len(text) > self.max_text_chars:
            return [self._too_large(source, self.max_text_chars)]
        text = text.replace("\x00", "")
        lines = _Lines(text)
        include = self._include(include_attribution, path)
        return self._finish(
            [
                self._finding(rule, source, lines, at)
                for rule, at in self._text_matches(text, include, field_source=source)
            ],
            source,
        )

    # commands ---------------------------------------------------------

    def _command_matches(self, command: SimpleCommand, rule: Rule) -> bool:
        if rule.scope == "word":
            return any(
                rule.regex.fullmatch(candidate)
                for word in command.words
                for candidate in _word_candidates(word)
            )
        if command.program not in rule.programs:
            return False
        args = " ".join(strip_value_options(command.args, rule.value_options))
        if not rule.regex.search(args):
            return False
        return not (rule.unless_regex is not None and rule.unless_regex.search(args))

    @staticmethod
    def _authored(parse: ShellParse) -> list[tuple[int, str]]:
        """Return (offset, text) pairs a publishing command carries, when there is one."""
        authoring = [simple for simple in parse.commands if is_authoring_command(simple)]
        if not authoring:
            return []
        texts: list[tuple[int, str]] = []
        for simple in authoring:
            lines: list[str] = []
            for arg in simple.args:
                lines.append(arg)
                if "=" in arg:
                    lines.append(arg.partition("=")[2])
            texts.append((simple.offset, "\n".join(lines)))
            texts.extend((simple.offset, fed) for fed in simple.stdin)
        for simple in parse.commands:
            if simple.program in ("echo", "printf") and simple.depth > 0:
                words = [a for a in simple.args if a not in ("-n", "-e", "-E")]
                texts.append((simple.offset, decode_escapes(" ".join(words))))
        texts.extend(parse.heredocs)
        return texts

    def _unread(self, label: str, reason: str) -> Finding:
        return self._engine_finding(
            BODY_FILE_RULE,
            f"A message file the command names was not judged: {reason}.",
            label,
        )

    def _body_text_findings(self, body: BodyFile, text: str, label: str) -> list[Finding]:
        """Judge the text of one message file. Positions are those of the file."""
        if len(text) > self.max_text_chars:
            return [self._too_large(label, self.max_text_chars)]
        include = _all if body.attribution else _not_attribution
        lines = _Lines(text)
        findings = [
            self._finding(rule, label, lines, at) for rule, at in self._text_matches(text, include)
        ]
        if body.kind != "json":
            return findings
        # A JSON request body escapes its line breaks, which hides a trailer that must
        # start a line, so its strings are judged decoded as well.
        try:
            decoded = json.loads(text)
        except (ValueError, RecursionError):
            return findings
        leaves: list[tuple[str, str | None, str]] = []
        try:
            self._collect(decoded, label, None, 0, leaves, [0])
        except _TooBig:
            findings.append(self._unread(label, "its JSON nests too deeply or holds too much"))
        for path, key, value in leaves:
            chosen = _all if key in _MESSAGE_KEYS else _not_attribution
            inner = _Lines(value)
            findings.extend(
                self._finding(rule, path, inner, at)
                for rule, at in self._text_matches(value, chosen)
            )
        return findings

    def _body_file_findings(self, parse: ShellParse, cwd: str) -> list[Finding]:
        """Read and judge every message file the publishing commands name."""
        findings: list[Finding] = []
        bodies = find_body_files(parse.commands, cwd, is_authoring_command)
        if len(bodies) > MAX_BODY_FILES:
            findings.append(self._unread(path_label(bodies[MAX_BODY_FILES].argument), REASON_COUNT))
        for body in bodies[:MAX_BODY_FILES]:
            label = path_label(body.paths[0] if body.paths else body.argument)
            if body.problem == REASON_STDIN and (body.command.stdin or parse.heredocs):
                # The text is in the command line and is judged with it.
                continue
            if body.problem is not None:
                findings.append(self._unread(label, body.problem))
                continue
            refusal = ""
            read = False
            for path in body.paths:
                try:
                    text = read_body_file(path)
                except FileRefused as refused:
                    refusal = refusal or str(refused)
                    continue
                read = True
                findings.extend(self._body_text_findings(body, text, path_label(path)))
            if not read:
                findings.append(self._unread(label, refusal))
        return findings

    def scan_command(
        self, command: str, source: str = "<command>", *, cwd: str | None = None
    ) -> list[Finding]:
        """Scan a shell command string.

        Command rules (scope ``args`` and ``word``) judge each simple command the
        shell would run, looking through pipes, substitutions and wrappers. Text
        rules of every family except attribution judge the whole command text and
        also the decoded shell words, so a secret passed as an argument is found even
        when quoting hides it. Attribution rules judge only the text a publishing
        command (a git commit, a gh pull request body and the like) carries, including
        text fed to it on standard input by a here-string or a piped echo or printf,
        plus heredoc bodies when such a command is present.

        With ``cwd``, a message file that a publishing command names (``git commit -F``,
        ``gh pr create --body-file``, ``gh api --input`` and the like) is read and its
        text is judged with every family. Such a finding names the file as its source.
        A file that cannot be read safely is a ``guardline-body-file-unread`` finding.
        A command that changes guardline's own settings is reported too, unless
        ``allow_config_edit``.

        Args:
            command: the command text.
            source: a label for findings.
            cwd: the folder the command runs in. Without it no message file is read.

        Returns:
            Findings ordered by position. Empty means clean. A command that hit a
            parser limit yields a ``guardline-command-too-complex`` finding.
        """
        if len(command) > self.max_command_chars:
            return [self._too_large(source, self.max_command_chars)]
        command = command.replace("\x00", "")
        lines = _Lines(command)
        parse: ShellParse = parse_shell(command)
        findings: list[Finding] = []
        if parse.exhausted:
            findings.append(
                self._engine_finding(
                    TOO_COMPLEX_RULE,
                    "The command has too many words or nests too deeply to judge.",
                    source,
                )
            )
        if cwd is not None and not self.allow_config_edit:
            for simple in parse.commands:
                if _changes_own_settings(simple):
                    findings.append(
                        self._engine_finding(
                            CONFIG_EDIT_RULE,
                            "A command that changes guardline's settings could switch the guard "
                            "off.",
                            source,
                        )
                    )
                    break
        for simple in parse.commands:
            for rule in self._command_rules:
                if self._command_matches(simple, rule):
                    findings.append(self._finding(rule, source, lines, simple.offset))
        raw = self._text_matches(command, _not_attribution)
        found = {rule.id for rule, _ in raw}
        for rule, at in raw:
            findings.append(self._finding(rule, source, lines, at))
        for simple in parse.commands:
            if all(word in command for word in simple.words):
                continue
            for rule, _ in self._text_matches("\n".join(simple.words), _not_attribution):
                if rule.id not in found:
                    found.add(rule.id)
                    findings.append(self._finding(rule, source, lines, simple.offset))
        for offset, text in self._authored(parse):
            for rule, _ in self._text_matches(text, _only_attribution):
                findings.append(self._finding(rule, source, lines, offset))
        if cwd is not None and self.read_body_files:
            findings.extend(self._body_file_findings(parse, cwd))
        return self._finish(findings, source)

    # payloads ---------------------------------------------------------

    @staticmethod
    def _append(
        out: list[tuple[str, str | None, str]], keys: list[int], leaf: tuple[str, str | None, str]
    ) -> None:
        """Add a string, unless the input already holds the most strings that are judged."""
        if len(out) - keys[0] >= MAX_PAYLOAD_LEAVES:
            raise _TooBig
        out.append(leaf)

    @staticmethod
    def _append_key(
        out: list[tuple[str, str | None, str]], keys: list[int], leaf: tuple[str, str | None, str]
    ) -> None:
        """Add a dictionary key, which has its own limit and is not a string of the input."""
        if keys[0] >= MAX_PAYLOAD_KEYS:
            raise _TooBig
        keys[0] += 1
        out.append(leaf)

    def _collect(
        self,
        value: Any,
        path: str,
        key: str | None,
        depth: int,
        out: list[tuple[str, str | None, str]],
        keys: list[int],
    ) -> None:
        if depth > MAX_PAYLOAD_DEPTH:
            raise _TooBig
        if isinstance(value, str):
            self._append(out, keys, (path, key, value))
        elif isinstance(value, dict):
            for name, item in value.items():
                label = name if name in _KNOWN_KEYS else "*"
                if isinstance(name, str):
                    # A key is text a tool may act on. It has no key of its own, so it is
                    # judged for tokens only. It counts toward the key limit and the size
                    # bound, and not toward the limit on strings.
                    self._append_key(out, keys, (f"{path}.{label}.<key>", None, name))
                self._collect(item, f"{path}.{label}", name, depth + 1, out, keys)
        elif isinstance(value, list):
            if key in _COMMAND_KEYS and value and all(isinstance(part, str) for part in value):
                joined = " ".join(shlex.quote(part) for part in value)
                self._append(out, keys, (path, key, joined))
                return
            for index, item in enumerate(value):
                self._collect(item, f"{path}[{index}]", key, depth + 1, out, keys)

    def _config_edit(self, tool: Any, tool_input: Any) -> Finding | None:
        if self.allow_config_edit or tool not in _EDIT_TOOLS or not isinstance(tool_input, dict):
            return None
        path = tool_input.get("file_path") or tool_input.get("notebook_path")
        if not isinstance(path, str) or not path:
            return None
        base = os.path.basename(path).lower()
        protected = base == "guardline.toml" or os.path.realpath(path) in self._protected
        if not protected and base == "pyproject.toml":
            protected = self._touches_guardline_table(path, tool_input)
        if not protected:
            return None
        return self._engine_finding(
            CONFIG_EDIT_RULE,
            "A write to a guardline configuration file could switch the guard off.",
            "tool_input.file_path",
        )

    @staticmethod
    def _touches_guardline_table(path: str, tool_input: dict[str, Any]) -> bool:
        pieces: list[str] = []
        for holder in [
            tool_input,
            *[e for e in tool_input.get("edits", []) if isinstance(e, dict)],
        ]:
            for key in ("content", "new_string", "old_string"):
                if isinstance(holder.get(key), str):
                    pieces.append(holder[key])
        if "tool.guardline" in "\n".join(pieces).lower():
            return True
        try:
            with open(path, "rb") as handle:
                existing = handle.read(DEFAULT_MAX_TEXT_CHARS).decode("utf-8", errors="replace")
        except OSError:
            return False
        return "tool.guardline" in existing.lower()

    def scan_payload(self, payload: Any) -> list[Finding]:
        """Scan a PreToolUse style tool call payload.

        The payload is a mapping with ``tool_name`` and ``tool_input``. Every string
        value of ``tool_input`` is judged, at any depth. A value under a key named
        ``command`` or ``cmd`` is a shell command and goes through ``scan_command``
        (a list of strings under such a key is joined as shell words). A value under
        an authored text key (``content``, ``new_string``, ``body``, ``message`` and
        the like) goes through ``scan_text`` with every family. Any other string goes
        through ``scan_text`` without the attribution family, so a credential in any
        field of any tool, including an MCP tool, is found. A dictionary key is judged
        the same way, as text without the attribution family. It counts toward the size
        bound and toward a limit of its own, ``MAX_PAYLOAD_KEYS``, and not toward the
        limit on strings. A Write, Edit or MultiEdit
        to a guardline configuration file is reported unless ``allow_config_edit``.

        Returns:
            Findings, each with a source such as ``tool_input.command``. Values under
            keys guardline does not know are labelled ``*``.
        """
        if not isinstance(payload, dict) or payload.get("tool_name") in _LOCAL_TOOLS:
            return []
        tool_input = payload.get("tool_input")
        if not isinstance(tool_input, dict | list):
            return []
        findings: list[Finding] = []
        guard = self._config_edit(payload.get("tool_name"), tool_input)
        if guard is not None:
            findings.append(guard)
        leaves: list[tuple[str, str | None, str]] = []
        try:
            self._collect(tool_input, "tool_input", None, 0, leaves, [0])
        except _TooBig:
            findings.append(
                self._engine_finding(
                    TOO_COMPLEX_RULE,
                    "The tool input nests too deeply or has too many values to judge.",
                    "tool_input",
                )
            )
        # The per leaf limits would let many leaves add up to far more work than one input.
        if sum(len(value) for _, _, value in leaves) > self.max_text_chars:
            findings.append(self._too_large("tool_input", self.max_text_chars))
            return findings
        commands = sum(len(value) for _, key, value in leaves if key in _COMMAND_KEYS)
        if commands > self.max_command_chars:
            findings.append(self._too_large("tool_input", self.max_command_chars))
            return findings
        named = payload.get("cwd")
        cwd = named if isinstance(named, str) and named else os.getcwd()
        target: str | None = None
        if payload.get("tool_name") in _EDIT_TOOLS and isinstance(tool_input, dict):
            written = tool_input.get("file_path") or tool_input.get("notebook_path")
            target = written if isinstance(written, str) else None
        for path, key, value in leaves:
            if key in _COMMAND_KEYS:
                findings.extend(self.scan_command(value, path, cwd=cwd))
            else:
                findings.extend(self._judge_text(value, path, key in _MESSAGE_KEYS, target))
            if len(findings) > MAX_FINDINGS:
                break
        return self._finish(findings, "tool_input", truncated=len(findings) > MAX_FINDINGS)


def scan_text(text: str, **options: Any) -> list[Finding]:
    """Scan text with the built-in rules. Keyword options are those of ``Scanner``."""
    return Scanner(**options).scan_text(text)


def scan_command(command: str, **options: Any) -> list[Finding]:
    """Scan a shell command with the built-in rules. Keyword options are those of ``Scanner``."""
    return Scanner(**options).scan_command(command)


def scan_payload(payload: Any, **options: Any) -> list[Finding]:
    """Scan a tool call payload with the built-in rules. Options are those of ``Scanner``."""
    return Scanner(**options).scan_payload(payload)


__all__ = [
    "BODY_FILE_RULE",
    "CONFIG_EDIT_RULE",
    "DEFAULT_MAX_COMMAND_CHARS",
    "DEFAULT_MAX_TEXT_CHARS",
    "FILE_SKIPPED_RULE",
    "MAX_FINDINGS",
    "TOO_COMPLEX_RULE",
    "TOO_LARGE_RULE",
    "TRUNCATED_RULE",
    "Scanner",
    "fenced_ranges",
    "is_authoring_command",
    "scan_command",
    "scan_payload",
    "scan_text",
    "strip_value_options",
]
