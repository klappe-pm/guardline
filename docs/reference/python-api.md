# Python API

This page lists every public name of the `guardline` package. The same rules and the same engine sit behind the command line, so a program that calls these functions gets the same verdicts. All functions are synchronous and have no side effects beyond reading the files they are told to read.

## Package

The package exports `Scanner`, `scan_text`, `scan_command`, `scan_payload`, `Finding`, `Rule`, `builtin_rules`, `load_rule_file`, `verify_rule_examples`, `GuardlineError`, `RuleError`, `ConfigError` and `__version__`.

### Scan Text

`scan_text(text, **options) -> list[Finding]` scans authored text with the built-in rules. Options are the keyword arguments of `Scanner`.

### Scan Command

`scan_command(command, **options) -> list[Finding]` scans a shell command string with the built-in rules. It has no folder to read from, so it reads no message file; use `Scanner.scan_command` with `cwd` for that.

### Scan Payload

`scan_payload(payload, **options) -> list[Finding]` scans a `PreToolUse` style payload (a mapping with `tool_input`).

### Scanner

`Scanner(rules=None, *, allow_fenced_attribution=False, max_text_chars=1048576, max_command_chars=65536, families=None, allow_config_edit=False, protected_paths=(), read_body_files=True, private_names_allow=())` applies a set of rules.

- `rules`: a sequence of `Rule`. Default: the built-in rules.
- `allow_fenced_attribution`: drop attribution findings inside a closed fenced code block.
- `max_text_chars`, `max_command_chars`: size limits. Over the limit, a scan returns one `guardline-input-too-large` finding.
- `families`: run only rules of these families.
- `allow_config_edit`: when False, `scan_payload` reports a Write, Edit or MultiEdit to a Guardline configuration file.
- `protected_paths`: extra files `scan_payload` protects the same way, such as the hook's own `--config` and rule files.
- `read_body_files`: when True, a message file that a publishing command names is read and judged wherever the folder the command runs in is known: in `scan_payload`, and in `scan_command` when `cwd` is given. See [hook protocol](hook-protocol.md#message-files).
- `private_names_allow`: glob patterns of file paths where rules of the `private-names` family do not report.

Attributes: `rules` (the active rules), `max_text_chars`, `max_command_chars` and `allow_fenced_attribution`.

Methods:

- `scan_text(text, source="<text>", *, include_attribution=True) -> list[Finding]`: text rules only; NUL characters are removed first.
- `scan_command(command, source="<command>", *, cwd=None) -> list[Finding]`: command rules per simple command, non-attribution text rules over the whole command, attribution rules over the text a publishing command carries. With `cwd`, the message files the command names are read from that folder and judged; without it none is read.
- `scan_payload(payload) -> list[Finding]`: see [hook protocol](hook-protocol.md).
- `oversize_finding(source) -> Finding`: the finding that stands for an input too large to scan.
- `skipped_finding(source) -> Finding`: the finding that stands for a file a directory scan did not read.

Findings are ordered by source and position, deduplicated by rule and position, and capped at 1000; past the cap a final `guardline-findings-truncated` finding is added.

### Finding

A frozen dataclass: `rule_id`, `family`, `description`, `source`, `offset`, `line`, `column`. `line` and `column` are one based. It has no field for the matched text. `to_dict()` returns a JSON ready mapping and `format_text()` returns `source:line:column: rule [family] description`.

### Rule

A frozen dataclass with the fields described in [rule file format](rule-file-format.md): `id`, `family`, `description`, `pattern`, `scope`, `programs`, `value_options`, `unless`, `ignore_case`, `example_fires`, `example_clean`, `origin`, and the compiled `regex` and `unless_regex`.

### Builtin Rules

`builtin_rules() -> tuple[Rule, ...]` returns every rule shipped in the package, read through `importlib.resources` and cached.

### Load Rule File

`load_rule_file(path) -> tuple[Rule, ...]` loads and validates a rule file. Raises `RuleError`.

### Verify Rule Examples

`verify_rule_examples(rule, ruleset=None) -> list[str]` returns a list of problems, empty when the rule fires on its fire example and not on its look-alike. Problems never quote an example.

### Errors

`GuardlineError` is the base class. `RuleError` is raised for an invalid rule file and `ConfigError` for an invalid configuration. Messages never contain matched text.

## Engine Module

- `fenced_ranges(text) -> list[tuple[int, int]]`: character ranges inside closed fenced code blocks.
- `strip_value_options(args, value_options) -> list[str]`: drops the word after each value taking option.
- `is_authoring_command(command) -> bool`: True for a command that publishes a message.
- `DEFAULT_MAX_TEXT_CHARS`, `DEFAULT_MAX_COMMAND_CHARS`, `MAX_FINDINGS`, `TOO_LARGE_RULE`, `TRUNCATED_RULE`, `TOO_COMPLEX_RULE`, `CONFIG_EDIT_RULE`, `FILE_SKIPPED_RULE`, `BODY_FILE_RULE`: the limits and engine rule ids.

## Bodyfiles Module

- `find_body_files(commands, cwd, is_authoring) -> list[BodyFile]`: the message files the publishing commands of one parsed command name. A `BodyFile` has `argument`, `kind` (`text` or `json`), `attribution`, `command`, `paths` (the absolute paths the argument can mean) and `problem` (why it cannot be read, or None).
- `read_body_file(path, limit=1048576) -> str`: the text of a regular file of at most `limit` bytes; raises `FileRefused` for anything else, with a reason and no content.
- `path_label(path) -> str`: a path made safe to print.
- `MAX_BODY_FILES`, `MAX_BODY_FILE_BYTES`: the limits.

## Optional Module

- `OPTIONAL_FAMILIES`: the names of the optional families, `house` and `private-names`.
- `optional_rules(family) -> tuple[Rule, ...]`: the packaged rules of one optional family; raises `ConfigError` for an unknown name.
- `load_private_terms(path) -> tuple[Rule, ...]`: read a private terms file into rules named `private-names-term-N`; raises `ConfigError`, naming the file and the line and never the term.
- `terms_file(configured, environ=None) -> Path | None`: the private terms file to read, from `GUARDLINE_PRIVATE_TERMS_FILE` or else the configuration.
- `refuse_terms_file_in_repository(path, starts)`: raises `ConfigError` when the file lies inside the repository being checked.
- `TERMS_FILE_VARIABLE`, `MAX_TERMS`, `MAX_TERM_CHARS`: the variable name and the limits.

## Shell Module

- `parse_shell(command) -> ShellParse`: splits a command into `SimpleCommand` items (`program`, `args`, `words`, `offset`, `depth`, `stdin`), data heredoc bodies as `(offset, text)`, and a `fallback` flag set when quotes were unbalanced and a lenient split was used, and an `exhausted` flag set when the token budget, the nesting depth or the command count ran out.

## Rules Module

- `parse_rules(text, origin) -> tuple[Rule, ...]`: parse rule file text.
- `merge_rules(base, extra) -> tuple[Rule, ...]`: combine rule sets; raises `RuleError` on a reused id.
- `unsafe_pattern_reason(pattern, flags=0) -> str | None`, `has_nested_quantifier(pattern, flags=0) -> bool` and `unbounded_repeat_warning(pattern, flags=0) -> str | None`: the loader's regular expression denial of service audit.

## Config Module

- `Config`: a frozen dataclass of the resolved keys.
- `load_config_file(path)`, `discover_config(start)`, `config_from_table(table, origin)`: read configuration; raise `ConfigError`.
- `build_ruleset(config, extra_rule_files=(), extra_disable=(), optional_families=(), environ=None)` and `build_scanner(config, *, extra_rule_files=(), extra_disable=(), families=None, allow_fenced_attribution=False, allow_config_edit=False, protected_paths=(), optional_families=(), environ=None)`: assemble the active rules and a `Scanner`. `optional_families` adds to the configured ones, and `environ` stands in for the process environment when the private terms file is looked up.
- `enabled_optional_families(config, extra=())` and `private_term_rules(config, environ=None)`: the optional families switched on, and the rules read from the private terms file.

## Initcmd Module

The code behind `guardline init`. It reads and writes the files you name and prints to the stream it is given.

- `known_families() -> tuple[str, ...]`: the family names of the built-in rules, sorted.
- `parse_families(text) -> tuple[str, ...]`: parse a comma separated list or `all` into canonical order; raises `ConfigError` for an empty list or an unknown family.
- `parse_hooks(values) -> tuple[str, ...]`: normalise snippet choices, dropping `none`; raises `ConfigError` when `none` is mixed with another choice.
- `render_body(mode, families) -> str` and `expected_table(mode, families) -> dict`: the TOML text written for a choice, and the table the loader reads back from it.
- `inspect_target(directory, target, *, force) -> (Path, str | None)`: check a target can be written and return its current text; raises `ConfigError`.
- `compose(path, old, mode, families, target) -> Plan`: build the new file text, and check it parses to the expected table; raises `ConfigError`. `Plan` has `path`, `old`, `new` and `diff()`.
- `guardline_executable() -> (str, bool)` and `hook_command(config_path) -> (str, bool)`: the command path and the hook command line; the boolean says whether an absolute path was found.
- `claude_code_snippet(command) -> str` and `pre_commit_snippet(mode) -> str`: the snippets.
- `run_init(args, out, cwd=None) -> int`: run the command.

## Settings Module

The code behind `guardline config set`, `guardline rules on` and `off`, and the local page.

- `load_settings(start, explicit=None) -> Settings`: read the file that applies in a folder, or the one named. `Settings` has `path`, `text`, `table`, `revision` and `config()`.
- `plan_change(settings, changes) -> Plan`: the new file text for a mapping of keys to values; `None` or an empty list removes a key. Raises `ConfigError` when guardline would refuse the result. Write it with `write_plan` of the initcmd module.
- `add_items(settings, key, items)`, `remove_items(settings, key, items)` and `switch_rules(settings, ids, *, on)`: plans for the common changes.

## UI Module

- `run_ui(out, folder, config=None, *, port=0, browser=True) -> int`: run the local page until it stops.

## Hook Module

- `run_hook(stdin_text, scanner, *, mode="block", deny_with="json") -> HookResult`: judge one payload. `HookResult` has `exit_code`, `stdout` and `stderr`.
- `deny_reason(findings)` and `startup_failure(message, mode, deny_with="json")`: build the reason text and the result for a hook that could not start.

## Diffscan Module

- `git_diff(repo, *, staged=False, base=None, paths=())`, `parse_added_lines(diff_text)` and `scan_added(scanner, added)`: scan the lines a diff adds.
