"""Add guardline's commands to MacBolt, a Mac app that runs saved commands: ``guardline macbolt``.

MacBolt keeps its commands in ``commands.json``, a list of groups. This module adds one group
and marks it with a ``managedBy`` key, which MacBolt ignores. Only that group is ever
replaced or removed. The rest of the file keeps its exact text.
"""

from __future__ import annotations

import json
import os
import shlex
import time
from pathlib import Path
from typing import IO, Any

from guardline.errors import ConfigError
from guardline.fileio import FileRefused, read_small_file
from guardline.initcmd import Plan, guardline_executable, write_plan

FOLDER_VARIABLE = "BOLT_DATA_DIR"
"""The environment variable that moves MacBolt's own folder. MacBolt reads it too."""

GROUP_TITLE = "Guardline"
OWNER_KEY = "managedBy"
OWNER = "guardline"
_SPACE = " \t\n"


def macbolt_folder() -> Path:
    """Return the folder MacBolt keeps its files in."""
    named = os.environ.get(FOLDER_VARIABLE, "").strip()
    if named:
        return Path(named).expanduser()
    return Path.home() / "Library" / "Application Support" / "MacBolt"


def command_group(executable: str) -> dict[str, Any]:
    """Return the group of commands MacBolt shows. None of them weakens a check."""
    run = shlex.quote(executable)
    commands = (
        ("Open The Settings Page", f"{run} ui"),
        (
            "Check Every File In This Project",
            f"{run} diff --base $(git hash-object -t tree /dev/null)",
        ),
        ("Check The Changes Not Committed Yet", f"{run} diff --base HEAD"),
        ("Check The Staged Changes", f"{run} diff --staged"),
        ("Show The Settings Of This Project", f"{run} config show"),
        ("Choose Settings For This Project", f"{run} init"),
    )
    return {
        "title": GROUP_TITLE,
        OWNER_KEY: OWNER,
        "symbol": "shield.fill",
        # The second command compares with git's empty tree, so every tracked line is checked.
        # Without report: false, MacBolt may save the output as a file in the project.
        "children": [
            {"title": title, "command": command, "report": False} for title, command in commands
        ],
    }


def _groups(text: str, path: Path) -> list[tuple[int, int, Any]]:
    """Return each top level entry with the place its text starts and ends."""
    try:
        whole = json.loads(text)
    except (ValueError, RecursionError):
        raise ConfigError(f"{path} is not valid JSON; nothing written") from None
    if not isinstance(whole, list):
        raise ConfigError(f"{path} is not a list of commands; nothing written")
    decoder = json.JSONDecoder()
    found = []
    at = text.index("[") + 1
    for _ in whole:
        while text[at] in _SPACE + ",":
            at += 1
        value, end = decoder.raw_decode(text, at)
        found.append((at, end, value))
        at = end
    return found


def _is_ours(value: object) -> bool:
    return isinstance(value, dict) and value.get(OWNER_KEY) == OWNER


def new_text(text: str, path: Path, wanted: dict[str, Any] | None) -> str:
    """Return the file with guardline's group set to ``wanted``, or without it for None.

    Raises:
        ConfigError: the file is not a list of commands, or holds a group of the same name
            that guardline did not make.
    """
    groups = _groups(text, path)
    ours = [index for index, (_, _, value) in enumerate(groups) if _is_ours(value)]
    if len(ours) > 1:
        raise ConfigError(f"{path} holds more than one group made by guardline; delete one first")
    rendered = json.dumps(wanted, indent=2, ensure_ascii=False).replace("\n", "\n  ")
    if ours:
        index = ours[0]
        start, end, value = groups[index]
        if value == wanted:
            return text
        if wanted is not None:
            return text[:start] + rendered + text[end:]
        if index:
            return text[: groups[index - 1][1]] + text[end:]
        if len(groups) > 1:
            return text[:start] + text[groups[1][0] :]
        return text[:start].rstrip() + text[end:].lstrip()
    if wanted is None:
        return text
    if any(isinstance(v, dict) and v.get("title") == GROUP_TITLE for _, _, v in groups):
        raise ConfigError(
            f"{path} already holds a group named {GROUP_TITLE} that guardline did not make; "
            "rename it first"
        )
    if groups:
        end = groups[-1][1]
        return f"{text[:end]},\n  {rendered}{text[end:]}"
    return f"[\n  {rendered}\n]\n"


def plan_macbolt(folder: Path, *, remove: bool) -> Plan:
    """Work out the change to MacBolt's commands.

    Raises:
        ConfigError: MacBolt has no commands file yet, or it cannot be changed safely.
    """
    path = folder / "commands.json"
    if path.is_symlink():
        raise ConfigError(f"{path} is a symbolic link; refusing to write through it")
    if not path.exists():
        raise ConfigError(f"{path} does not exist; open MacBolt once so that it makes the file")
    try:
        text = read_small_file(path).decode("utf-8")
    except FileRefused as refusal:
        raise ConfigError(f"{path} cannot be read: {refusal}") from None
    except (OSError, UnicodeDecodeError) as error:
        raise ConfigError(f"{path} cannot be read: {error.__class__.__name__}") from None
    if "\r" in text:
        raise ConfigError(f"{path} has Windows line endings; save it with plain ones first")
    executable, found = guardline_executable()
    if not found and not remove:
        raise ConfigError("the guardline command was not found, so MacBolt could not run it")
    new = new_text(text, path, None if remove else command_group(executable))
    others = [value for _, _, value in _groups(text, path) if not _is_ours(value)]
    if others != [value for _, _, value in _groups(new, path) if not _is_ours(value)]:
        raise ConfigError(f"{path} cannot be changed without touching your own commands")
    return Plan(path, text, new)


def save_backup(plan: Plan) -> Path:
    """Copy the file as it is now beside it, readable by its owner only.

    Raises:
        ConfigError: the copy cannot be made.
    """
    first = plan.path.with_name(
        f"{plan.path.name}.before-guardline-{time.strftime('%Y%m%d-%H%M%S')}"
    )
    backup, count = first, 1
    while os.path.lexists(backup):
        count += 1
        backup = first.with_name(f"{first.name}-{count}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        with os.fdopen(os.open(backup, flags, 0o600), "w", encoding="utf-8") as handle:
            handle.write(plan.old or "")
    except OSError as error:
        raise ConfigError(
            f"{backup} cannot be written ({error.__class__.__name__}); nothing changed"
        ) from None
    return backup


def run_macbolt(out: IO[str], folder: Path, *, apply: bool, remove: bool) -> int:
    """Show the change to MacBolt's commands, and make it when ``apply`` is set."""
    plan = plan_macbolt(folder, remove=remove)
    if plan.new == plan.old:
        out.write(f"No change: {plan.path}\n")
        return 0
    out.write(plan.diff())
    if not apply:
        out.write("Nothing written. Run it again with --apply to make this change.\n")
        return 0
    backup = save_backup(plan)
    write_plan(plan)
    out.write(f"Wrote {plan.path}\nThe file as it was: {backup}\n")
    out.write("MacBolt shows the change the next time you open it.\n")
    return 0
