"""Change one setting of a guardline configuration without rewriting the rest of the file.

``guardline config set``, ``guardline rules on`` and ``off``, and the local page of
``guardline ui`` all change settings through this module. Comments and other keys stay
as they are. The new text is parsed and used to build a scanner before it is written, so
a change that guardline could not load is refused and nothing is written.
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from guardline.config import (
    MODES,
    Config,
    build_ruleset,
    build_scanner,
    config_from_table,
    find_config,
)
from guardline.errors import ConfigError
from guardline.fileio import FileRefused, read_small_file
from guardline.initcmd import OWN_HEADER, TABLE_HEADER, Plan

LIST_KEYS = (
    "families",
    "optional_families",
    "disable",
    "exclude",
    "rule_files",
    "private_names_allow",
)
NUMBER_KEYS = ("max_text_chars", "max_command_chars")
KEYS = ("mode", *LIST_KEYS, *NUMBER_KEYS, "private_terms_file", "private_terms_required")
"""Every configuration key, in the order messages list them."""

LONG_LINE = 88


@dataclass(frozen=True)
class Settings:
    """A configuration file as it is now, ready to change.

    Attributes:
        path: the file, which may not exist yet.
        text: its text, or None when it does not exist.
        table: the guardline keys it holds.
    """

    path: Path
    text: str | None
    table: dict[str, Any]

    @property
    def revision(self) -> str:
        """Identify this exact text, so a change made meanwhile is noticed."""
        return hashlib.sha256((self.text or "").encode("utf-8")).hexdigest()

    def config(self) -> Config:
        """Return the validated configuration.

        Raises:
            ConfigError: the file holds an invalid value.
        """
        if self.text is None:
            return Config()
        return config_from_table(self.table, self.path)


def _new_file_folder(start: Path) -> Path:
    """Return the top of the repository that holds ``start``, or ``start`` outside one."""
    folder = start.resolve()
    for candidate in (folder, *folder.parents):
        if (candidate / ".git").exists():
            return candidate
    return folder


def _table_of(document: dict[str, Any], path: Path) -> dict[str, Any]:
    if path.name != "pyproject.toml":
        return document
    tool = document.get("tool", {})
    table = tool.get("guardline", {}) if isinstance(tool, dict) else {}
    return table if isinstance(table, dict) else {}


def load_settings(start: Path, explicit: Path | None = None) -> Settings:
    """Read the configuration that applies in ``start``, or the file ``explicit`` names.

    With no configuration, the result names a ``guardline.toml`` that does not exist yet,
    at the top of the repository.

    Raises:
        ConfigError: the file is a symbolic link, or cannot be read as TOML.
    """
    path = explicit or find_config(start) or _new_file_folder(start) / "guardline.toml"
    if path.is_symlink():
        raise ConfigError(f"{path} is a symbolic link; refusing to write through it")
    if not path.exists():
        return Settings(path, None, {})
    try:
        # Universal newlines, as write_plan reads the file again before it replaces it.
        text = read_small_file(path).decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
        document = tomllib.loads(text)
    except FileRefused as refusal:
        raise ConfigError(f"{path}: cannot read configuration: {refusal}") from None
    except (OSError, UnicodeDecodeError, RecursionError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(
            f"{path}: cannot read configuration: {error.__class__.__name__}"
        ) from None
    return Settings(path, text, _table_of(document, path))


def _render(key: str, value: object) -> str:
    """Return ``key = value`` as TOML. A long list gets one item on each line."""
    if isinstance(value, list):
        items = [json.dumps(item, ensure_ascii=False) for item in value]
        line = f"{key} = [{', '.join(items)}]\n"
        if len(line) <= LONG_LINE:
            return line
        return f"{key} = [\n" + "".join(f"    {item},\n" for item in items) + "]\n"
    return f"{key} = {json.dumps(value, ensure_ascii=False)}\n"


def _region(lines: list[str], path: Path) -> tuple[int, int]:
    """Return the lines that hold guardline's own keys, as a start and an end."""
    start = 0
    if path.name == "pyproject.toml":
        header = next((i for i, x in enumerate(lines) if OWN_HEADER.fullmatch(x.rstrip())), None)
        if header is None:
            if lines and lines[-1].strip():
                lines.append("\n")
            lines.append("[tool.guardline]\n")
            header = len(lines) - 1
        start = header + 1
    end = next(
        (i for i in range(start, len(lines)) if TABLE_HEADER.fullmatch(lines[i].rstrip())),
        len(lines),
    )
    return start, end


def _value_end(lines: list[str], at: int, end: int) -> int:
    """Return the line after the assignment that starts at ``at``, which may span lines."""
    for stop in range(at + 1, end + 1):
        try:
            tomllib.loads("".join(lines[at:stop]))
        except tomllib.TOMLDecodeError:
            continue
        return stop
    return at + 1


def _replace_key(lines: list[str], path: Path, key: str, rendered: str | None) -> None:
    start, end = _region(lines, path)
    assignment = re.compile(rf"\s*{re.escape(key)}\s*=")
    at = next((i for i in range(start, end) if assignment.match(lines[i])), None)
    new = [] if rendered is None else [rendered]
    if at is not None:
        lines[at : _value_end(lines, at, end)] = new
        return
    while end > start and not lines[end - 1].strip():
        end -= 1
    lines[end:end] = new


def plan_change(settings: Settings, changes: Mapping[str, object]) -> Plan:
    """Work out the new file text. A value of None, or an empty list, removes the key.

    Raises:
        ConfigError: a key is unknown, the result is a configuration guardline would
            refuse, or the file is written in a way that cannot be edited safely.
    """
    unknown = sorted(set(changes) - set(KEYS))
    if unknown:
        raise ConfigError(f"unknown setting: {', '.join(unknown)} (settings: {', '.join(KEYS)})")
    text = settings.text or ""
    if text and not text.endswith("\n"):
        text += "\n"
    lines = text.splitlines(keepends=True)
    wanted = dict(settings.table)
    for key, value in changes.items():
        if value is None or value == []:
            if key in wanted:
                del wanted[key]
                _replace_key(lines, settings.path, key, None)
        elif wanted.get(key) != value or key not in wanted:
            wanted[key] = value
            _replace_key(lines, settings.path, key, _render(key, value))
    new = "".join(lines)
    build_scanner(config_from_table(wanted, settings.path))
    try:
        new.encode("utf-8")
        written = _table_of(tomllib.loads(new), settings.path)
    except (UnicodeEncodeError, tomllib.TOMLDecodeError):
        written = {}
    if written != wanted:
        raise ConfigError(
            f"{settings.path}: cannot change this file safely; edit it by hand instead"
        )
    return Plan(settings.path, settings.text, new)


def parse_value(key: str, words: Sequence[str]) -> object:
    """Turn command line words into the value of ``key``.

    Raises:
        ConfigError: the key is unknown or the words do not fit its type.
    """
    if key not in KEYS:
        raise ConfigError(f"unknown setting: {key} (settings: {', '.join(KEYS)})")
    if key in LIST_KEYS:
        return list(dict.fromkeys(words))
    if len(words) != 1:
        raise ConfigError(f"{key} takes one value")
    word = words[0]
    if key == "mode" and word not in MODES:
        raise ConfigError(f"mode must be one of: {', '.join(MODES)}")
    if key == "private_terms_required":
        if word not in ("true", "false"):
            raise ConfigError(f"{key} must be true or false")
        return word == "true"
    if key in NUMBER_KEYS:
        if not re.fullmatch(r"[0-9]{1,12}", word):
            raise ConfigError(f"{key} must be a whole number")
        return int(word)
    return word


def list_value(settings: Settings, key: str) -> list[str]:
    """Return the current items of a list setting.

    Raises:
        ConfigError: the key does not hold a list.
    """
    if key not in LIST_KEYS:
        raise ConfigError(f"{key} is not a list (lists: {', '.join(LIST_KEYS)})")
    settings.config()
    return list(settings.table.get(key, []))


def add_items(settings: Settings, key: str, items: Sequence[str]) -> Plan:
    """Plan adding items to a list setting."""
    return plan_change(settings, {key: list(dict.fromkeys([*list_value(settings, key), *items]))})


def remove_items(settings: Settings, key: str, items: Sequence[str]) -> Plan:
    """Plan removing items from a list setting.

    Raises:
        ConfigError: an item is not in the list, or the list of families would be empty,
            which would switch every family on instead of off.
    """
    current = list_value(settings, key)
    missing = sorted(set(items) - set(current))
    if missing:
        raise ConfigError(f"not in {key}: {', '.join(missing)}")
    kept = [item for item in current if item not in items]
    if key == "families" and not kept:
        raise ConfigError("families must keep at least one family; to run all: config unset")
    return plan_change(settings, {key: kept})


def switch_rules(settings: Settings, ids: Sequence[str], *, on: bool) -> Plan:
    """Plan turning rules on or off by id.

    Raises:
        ConfigError: an id names no rule of this configuration.
    """
    config = settings.config()
    known = {rule.id for rule in build_ruleset(replace(config, disable=()))}
    unknown = sorted(set(ids) - known)
    if unknown:
        raise ConfigError(f"unknown rule: {', '.join(unknown)}; see guardline rules list")
    if on:
        disable = [item for item in config.disable if item not in ids]
    else:
        disable = list(dict.fromkeys([*config.disable, *ids]))
    return plan_change(settings, {"disable": disable})
