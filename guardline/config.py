"""Read guardline configuration and assemble the rule set.

Configuration comes from ``guardline.toml`` (top level keys) or from the
``[tool.guardline]`` table of ``pyproject.toml``. The nearest file found walking up
from the starting directory wins, and ``guardline.toml`` wins over ``pyproject.toml``
in the same directory. The walk stops at the first directory that holds a ``.git``
entry. There is deliberately no configuration key that turns on the fenced
attribution exception: it is a per run switch only.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from guardline.engine import DEFAULT_MAX_COMMAND_CHARS, DEFAULT_MAX_TEXT_CHARS, Scanner
from guardline.errors import ConfigError
from guardline.fileio import FileRefused, read_small_file
from guardline.model import Rule
from guardline.optional import (
    PRIVATE_NAMES_FAMILY,
    TERMS_FILE_VARIABLE,
    load_private_terms,
    optional_rules,
    refuse_terms_file_in_repository,
    terms_file,
)
from guardline.rules import builtin_rules, load_rule_file, merge_rules

MODES = ("report", "block")
CONFIG_NAMES = ("guardline.toml", "pyproject.toml")
MAX_TEXT_CHARS_CAP = 16 * 1024 * 1024
"""Largest ``max_text_chars`` a configuration may set: 16 MiB of characters."""
MAX_COMMAND_CHARS_CAP = 1024 * 1024
"""Largest ``max_command_chars`` a configuration may set: 1 MiB of characters."""
_KEYS = frozenset(
    {"mode", "disable", "rule_files", "families", "exclude", "max_text_chars", "max_command_chars"}
    | {"optional_families", "private_terms_file", "private_terms_required", "private_names_allow"}
)


@dataclass(frozen=True)
class Config:
    """Resolved configuration.

    Attributes:
        mode: ``report``, ``block`` or None when the file does not say.
        disable: rule ids to turn off.
        rule_files: extra rule files, already resolved against the config file's directory.
        families: when set, only these families run.
        exclude: glob patterns of paths the file scan skips.
        max_text_chars: text size limit, or None for the default.
        max_command_chars: shell command size limit, or None for the default.
        optional_families: the optional families switched on, such as ``house``.
        private_terms_file: the private terms file for the ``private-names`` family,
            already resolved against the config file's directory, or None.
        private_terms_required: when True, the ``private-names`` family refuses to run
            without a private terms file.
        private_names_allow: glob patterns of paths where the ``private-names`` family
            does not report.
        origin: the file the values came from, or None for defaults.
    """

    mode: str | None = None
    disable: tuple[str, ...] = ()
    rule_files: tuple[Path, ...] = ()
    families: tuple[str, ...] | None = None
    exclude: tuple[str, ...] = ()
    max_text_chars: int | None = None
    max_command_chars: int | None = None
    optional_families: tuple[str, ...] = ()
    private_terms_file: Path | None = None
    private_terms_required: bool = False
    private_names_allow: tuple[str, ...] = ()
    origin: Path | None = None


def _string_list(table: dict[str, Any], key: str, origin: Path) -> tuple[str, ...]:
    value = table.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise ConfigError(f"{origin}: {key} must be a list of non-empty strings")
    return tuple(value)


def _limit(table: dict[str, Any], key: str, origin: Path, cap: int) -> int | None:
    value = table.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ConfigError(f"{origin}: {key} must be a positive integer")
    if value > cap:
        raise ConfigError(f"{origin}: {key} must be a positive integer of at most {cap}")
    return value


def _confined(items: tuple[str, ...], origin: Path) -> tuple[Path, ...]:
    """Resolve rule file paths against the config directory and keep them inside it."""
    root = origin.parent.resolve()
    resolved: list[Path] = []
    for item in items:
        path = (root / item).resolve()
        if not path.is_relative_to(root):
            raise ConfigError(f"{origin}: a rule_files entry leaves the configuration directory")
        resolved.append(path)
    return tuple(resolved)


def _terms_path(table: dict[str, Any], origin: Path) -> Path | None:
    """Resolve ``private_terms_file``. It may leave the directory: it belongs outside the tree."""
    value = table.get("private_terms_file")
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{origin}: private_terms_file must be a non-empty string")
    path = Path(value).expanduser()
    return path if path.is_absolute() else origin.parent / path


def config_from_table(table: dict[str, Any], origin: Path) -> Config:
    """Validate a configuration table and resolve it.

    Raises:
        ConfigError: the table has an unknown key, a value of the wrong type, or an
            empty ``families`` list, which would leave no rule to run.
    """
    unknown = sorted(set(table) - _KEYS)
    if unknown:
        raise ConfigError(f"{origin}: unknown key(s): {', '.join(unknown)}")
    mode = table.get("mode")
    if mode is not None and mode not in MODES:
        raise ConfigError(f"{origin}: mode must be one of {', '.join(MODES)}")
    families = _string_list(table, "families", origin) if "families" in table else None
    if families == ():
        raise ConfigError(f"{origin}: families must name at least one family")
    optional = _string_list(table, "optional_families", origin)
    for family in optional:
        optional_rules(family)
    required = table.get("private_terms_required", False)
    if not isinstance(required, bool):
        raise ConfigError(f"{origin}: private_terms_required must be true or false")
    return Config(
        mode=mode,
        disable=_string_list(table, "disable", origin),
        rule_files=_confined(_string_list(table, "rule_files", origin), origin),
        families=families,
        exclude=_string_list(table, "exclude", origin),
        max_text_chars=_limit(table, "max_text_chars", origin, MAX_TEXT_CHARS_CAP),
        max_command_chars=_limit(table, "max_command_chars", origin, MAX_COMMAND_CHARS_CAP),
        optional_families=optional,
        private_terms_file=_terms_path(table, origin),
        private_terms_required=required,
        private_names_allow=_string_list(table, "private_names_allow", origin),
        origin=origin,
    )


def _read(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(read_small_file(path).decode("utf-8"))
    except FileRefused as refusal:
        raise ConfigError(f"{path}: cannot read configuration: {refusal}") from None
    except (OSError, UnicodeDecodeError, RecursionError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(
            f"{path}: cannot read configuration: {error.__class__.__name__}"
        ) from None


def load_config_file(path: Path) -> Config:
    """Load one configuration file explicitly named by the user.

    A file named ``pyproject.toml`` is read from its ``[tool.guardline]`` table, and any
    other file is read from its top level keys.

    Raises:
        ConfigError: the file cannot be read or is invalid.
    """
    document = _read(path)
    if path.name == "pyproject.toml":
        tool = document.get("tool", {})
        table = tool.get("guardline") if isinstance(tool, dict) else None
        if not isinstance(table, dict):
            raise ConfigError(f"{path}: no [tool.guardline] table")
        return config_from_table(table, path)
    return config_from_table(document, path)


def find_config(start: Path) -> Path | None:
    """Find the nearest configuration file walking up from ``start``, or None."""
    directory = start.resolve()
    while True:
        guardline_toml = directory / "guardline.toml"
        if guardline_toml.is_file():
            return guardline_toml
        pyproject = directory / "pyproject.toml"
        if pyproject.is_file():
            tool = _read(pyproject).get("tool", {})
            if isinstance(tool, dict) and isinstance(tool.get("guardline"), dict):
                return pyproject
        if (directory / ".git").exists() or directory.parent == directory:
            return None
        directory = directory.parent


def discover_config(start: Path) -> Config:
    """Load the nearest configuration walking up from ``start``.

    Returns:
        The configuration, or defaults when none is found.
    """
    path = find_config(start)
    return Config() if path is None else load_config_file(path)


def enabled_optional_families(config: Config, extra: Sequence[str] = ()) -> tuple[str, ...]:
    """Return the optional families a configuration and a command line switch on, in order."""
    return tuple(dict.fromkeys((*config.optional_families, *extra)))


def private_term_rules(
    config: Config, environ: Mapping[str, str] | None = None
) -> tuple[Rule, ...]:
    """Return the rules read from the private terms file, for the ``private-names`` family.

    The file is named by ``GUARDLINE_PRIVATE_TERMS_FILE`` or by ``private_terms_file``.
    With no file named the result is empty, unless ``private_terms_required`` is set.

    Raises:
        ConfigError: a file is required and none is named, a named file cannot be read
            or holds no usable term, or the file is inside the repository being checked.
    """
    path = terms_file(config.private_terms_file, environ)
    if path is None:
        if config.private_terms_required:
            raise ConfigError(
                "the private-names family requires a private terms file and none is named; "
                f"set {TERMS_FILE_VARIABLE} or private_terms_file"
            )
        return ()
    starts = (Path.cwd(), *((config.origin.parent,) if config.origin else ()))
    refuse_terms_file_in_repository(path, starts)
    return load_private_terms(path)


def build_ruleset(
    config: Config,
    extra_rule_files: Sequence[Path] = (),
    extra_disable: Sequence[str] = (),
    optional_families: Sequence[str] = (),
    environ: Mapping[str, str] | None = None,
) -> tuple[Rule, ...]:
    """Combine built-in rules, optional families, custom rule files and disables.

    Raises:
        RuleError: a rule file is invalid or reuses an id.
        ConfigError: a disabled id names no rule, an optional family is unknown, or the
            private terms file is required and missing or cannot be used.
    """
    rules = builtin_rules()
    enabled = enabled_optional_families(config, optional_families)
    for family in enabled:
        rules = merge_rules(rules, optional_rules(family))
    if PRIVATE_NAMES_FAMILY in enabled:
        rules = merge_rules(rules, private_term_rules(config, environ))
    for path in (*config.rule_files, *extra_rule_files):
        rules = merge_rules(rules, load_rule_file(path))
    known = {rule.id for rule in rules}
    disabled = {*config.disable, *extra_disable}
    unknown = sorted(disabled - known)
    if unknown:
        raise ConfigError(f"unknown rule id(s) in disable: {', '.join(unknown)}")
    return tuple(rule for rule in rules if rule.id not in disabled)


def build_scanner(
    config: Config,
    *,
    extra_rule_files: Sequence[Path] = (),
    extra_disable: Sequence[str] = (),
    families: Sequence[str] | None = None,
    allow_fenced_attribution: bool = False,
    allow_session_link_field: bool = False,
    allow_config_edit: bool = False,
    protected_paths: Sequence[str] = (),
    optional_families: Sequence[str] = (),
    environ: Mapping[str, str] | None = None,
) -> Scanner:
    """Build a ``Scanner`` from a configuration and command line overrides.

    Raises:
        ConfigError: a chosen family matches no active rule, or the configuration leaves
            no active rule at all. Either would give the scanner no rules, so block mode
            would pass everything.
    """
    rules = build_ruleset(config, extra_rule_files, extra_disable, optional_families, environ)
    if not rules:
        raise ConfigError("the configuration leaves no active rules")
    chosen = families if families else config.families
    if not families and chosen is not None:
        # A configuration that narrows the families and also switches an optional one on
        # means both, so the optional family is not dropped by the narrowing.
        enabled = enabled_optional_families(config, optional_families)
        chosen = tuple(dict.fromkeys((*chosen, *enabled)))
    if chosen is not None:
        if not chosen:
            raise ConfigError("the configuration leaves no active rules")
        present = {rule.family for rule in rules}
        unknown = sorted(set(chosen) - present)
        if unknown:
            raise ConfigError(
                f"unknown family(s): {', '.join(unknown)} "
                f"(active families: {', '.join(sorted(present))})"
            )
    return Scanner(
        rules,
        allow_fenced_attribution=allow_fenced_attribution,
        allow_session_link_field=allow_session_link_field,
        allow_config_edit=allow_config_edit,
        protected_paths=protected_paths,
        private_names_allow=config.private_names_allow,
        max_text_chars=config.max_text_chars or DEFAULT_MAX_TEXT_CHARS,
        max_command_chars=config.max_command_chars or DEFAULT_MAX_COMMAND_CHARS,
        families=chosen,
    )
