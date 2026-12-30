"""Optional rule families: packaged rules that are off until a project switches them on.

The three built-in families always load. The families here ship in the package as rule
data too, under ``guardline/data/optional``, and load only when a configuration names
them in ``optional_families`` or a command passes ``--optional-family``.

The ``private-names`` family also reads a project's own terms at run time, from a file
kept outside the repository. The package ships no terms. A term never appears in a rule
id, a description, a finding or an error message: a term rule is named by the line of
the terms file it came from.
"""

from __future__ import annotations

import functools
import os
import re
from collections.abc import Mapping
from importlib import resources
from pathlib import Path

from guardline.audit import unsafe_pattern_reason
from guardline.errors import ConfigError
from guardline.fileio import FileRefused, read_small_file
from guardline.model import Rule
from guardline.rules import parse_rules

HOUSE_FAMILY = "house"
PRIVATE_NAMES_FAMILY = "private-names"
OPTIONAL_FAMILIES = (HOUSE_FAMILY, PRIVATE_NAMES_FAMILY)
"""The rule families that ship with the package and are off by default."""

TERMS_FILE_VARIABLE = "GUARDLINE_PRIVATE_TERMS_FILE"
"""The environment variable that names the private terms file. It wins over the configuration."""

MAX_TERMS = 2000
"""Most terms one terms file may hold."""

MAX_TERM_CHARS = 500
"""Longest term or pattern accepted, in characters."""

PATTERN_PREFIX = "re:"
"""A terms file line that starts with this is a regular expression, not a literal term."""


@functools.cache
def optional_rules(family: str) -> tuple[Rule, ...]:
    """Return the packaged rules of one optional family.

    Raises:
        ConfigError: the name is not an optional family.
    """
    if family not in OPTIONAL_FAMILIES:
        raise ConfigError(
            f"unknown optional family: {family} (optional families: {', '.join(OPTIONAL_FAMILIES)})"
        )
    entry = resources.files("guardline").joinpath("data", "optional", f"{family}.toml")
    return parse_rules(entry.read_text(encoding="utf-8"), entry.name)


def terms_file(configured: Path | None, environ: Mapping[str, str] | None = None) -> Path | None:
    """Return the private terms file to read: the environment's, else the configuration's."""
    named = (os.environ if environ is None else environ).get(TERMS_FILE_VARIABLE, "").strip()
    if named:
        return Path(named).expanduser()
    return configured


def _repository_root(start: Path) -> Path | None:
    directory = start
    while True:
        if (directory / ".git").exists():
            return directory
        if directory.parent == directory:
            return None
        directory = directory.parent


def refuse_terms_file_in_repository(path: Path, starts: tuple[Path, ...]) -> None:
    """Refuse a terms file that lies inside the repository being checked.

    The terms are private, so the file that lists them must not be one a commit could
    carry. ``starts`` are the folders that say which repository is being checked: the
    configuration file's folder and the current folder.

    Raises:
        ConfigError: the file is inside the repository that holds one of ``starts``.
    """
    resolved = path.resolve()
    for start in starts:
        root = _repository_root(start.resolve())
        if root is not None and resolved.is_relative_to(root):
            raise ConfigError(
                f"{path}: the private terms file is inside the repository; "
                "keep it outside, so the terms are never committed"
            )


def load_private_terms(path: Path) -> tuple[Rule, ...]:
    """Read a private terms file into rules of the ``private-names`` family.

    One term per line. A blank line and a line that starts with ``#`` are skipped. A line
    that starts with ``re:`` is a regular expression, audited like a rule pattern. Any
    other line is a literal term. Both match without regard to case.

    Raises:
        ConfigError: the file cannot be read, holds no term, holds too many, or a line
            is not usable. The message names the file and the line, never the term.
    """
    try:
        text = read_small_file(path).decode("utf-8")
    except FileRefused as refusal:
        raise ConfigError(f"{path}: cannot read the private terms file: {refusal}") from None
    except (OSError, UnicodeDecodeError) as error:
        raise ConfigError(
            f"{path}: cannot read the private terms file: {error.__class__.__name__}"
        ) from None
    flags = re.MULTILINE | re.IGNORECASE
    rules: list[Rule] = []
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if len(rules) >= MAX_TERMS:
            raise ConfigError(f"{path}: the private terms file holds more than {MAX_TERMS} terms")
        is_pattern = line.startswith(PATTERN_PREFIX)
        source = line[len(PATTERN_PREFIX) :].strip() if is_pattern else re.escape(line)
        regex = _compile_term(source, flags) if len(line) <= MAX_TERM_CHARS else None
        if regex is None:
            raise ConfigError(
                f"{path}: line {number}: not a usable term (too long, not a valid or safe "
                "regular expression, or one that matches the empty string)"
            )
        rules.append(
            Rule(
                id=f"private-names-term-{number}",
                family=PRIVATE_NAMES_FAMILY,
                description=f"A private term, from line {number} of the private terms file.",
                pattern=source,
                scope="text",
                programs=frozenset(),
                value_options=frozenset(),
                unless=None,
                ignore_case=True,
                example_fires="",
                example_clean="",
                origin="private terms file",
                regex=regex,
                unless_regex=None,
            )
        )
    if not rules:
        raise ConfigError(f"{path}: the private terms file holds no terms")
    return tuple(rules)


def _compile_term(source: str, flags: int) -> re.Pattern[str] | None:
    try:
        compiled = re.compile(source, flags)
    except (re.error, RecursionError, OverflowError):
        return None
    if unsafe_pattern_reason(source, flags) or compiled.search("") is not None:
        return None
    return compiled


__all__ = [
    "HOUSE_FAMILY",
    "MAX_TERMS",
    "MAX_TERM_CHARS",
    "OPTIONAL_FAMILIES",
    "PRIVATE_NAMES_FAMILY",
    "TERMS_FILE_VARIABLE",
    "load_private_terms",
    "optional_rules",
    "refuse_terms_file_in_repository",
    "terms_file",
]
