# Configuration

This page lists every configuration key and says how the file is found. Configuration is optional; with none, every built-in rule runs and the mode is `block`. `guardline init` writes a file with the `mode` and `families` keys, `guardline config set` and `guardline ui` change any file later, and `guardline config show` prints what is active; see the [cli reference](cli.md).

## Where It Lives

Either a `guardline.toml` with the keys at the top level, or a `[tool.guardline]` table in `pyproject.toml`. Guardline starts in the current directory (for `diff`, the `--repo` directory) and walks up. In each directory `guardline.toml` is tried before `pyproject.toml`, and a `pyproject.toml` without a `[tool.guardline]` table is skipped. The walk stops after the first directory that holds a `.git` entry, or at the filesystem root. `--config PATH` names one file and skips the search, and `--no-config` ignores all files. `guardline hook` never searches: it reads a file only when `--config PATH` names one.

## Keys

An unknown key is an error, so a misspelled key cannot silently do nothing.

The file must be a regular file of at most 1 MiB, in UTF-8, and not nested absurdly deep. A FIFO, a device, an oversized file, bytes that are not UTF-8 and a document nested past the parser's recursion limit are all configuration errors, so none of them can hang the hook or surface as an unexpected exception. A symbolic link to a regular file is followed.

| key | type | default | meaning |
| --- | --- | --- | --- |
| `mode` | `"report"` or `"block"` | `"block"` | `report` prints findings and exits 0, `block` exits 1 on a finding. The `--mode` option wins. |
| `disable` | list of strings | `[]` | rule ids to turn off. An id that names no loaded rule is an error, and so is a list that turns off every rule. |
| `rule_files` | list of strings | `[]` | extra rule files; relative paths are resolved against the configuration file's directory and must stay inside it, so a configuration cannot pull in a rule file from elsewhere; a path that leaves the directory is an error. An id that a built-in rule or another file already uses is an error. |
| `families` | list of strings | all | run only rules of these families. The `--family` option wins. An empty list is an error, because it would leave no rule to run. |
| `exclude` | list of strings | `[]` | glob patterns of paths that `guardline scan`, `guardline diff` and `guardline ci` skip, matched against the whole path and the file name. `scan` matches the path as it was given, and `diff` and `ci` match the path from the top of the repository, so write patterns from the top and run `scan` there, as pre-commit does. |
| `max_text_chars` | positive integer | `1048576` | longest text, in characters, that one scan accepts. For the hook it also bounds all string values and all dictionary keys of one tool input together, and four times it bounds the whole payload in bytes. At most `16777216` (16 MiB); a larger value is a configuration error. |
| `optional_families` | list of strings | `[]` | optional rule families to switch on: `house` and `private-names`. An unknown name is an error. A family named here also runs when `families` narrows the built-in ones. The `--optional-family` option adds to the list. See the [rules reference](rules.md#optional-families). |
| `private_terms_file` | string | none | for the `private-names` family: the private terms file, one term per line. A relative path is resolved against the configuration file's directory and, unlike `rule_files`, may leave it, because the file belongs outside the repository. A file inside the repository being checked is an error. The `GUARDLINE_PRIVATE_TERMS_FILE` environment variable wins over this key. A file that is named and cannot be read, or holds no term, is an error. |
| `private_terms_required` | `true` or `false` | `false` | for the `private-names` family: when `true`, running without a private terms file is an error (exit 2, and a deny in the hook), not a pass. When `false` and no file is named, only the shipped shapes run. |
| `private_names_allow` | list of strings | `[]` | glob patterns of file paths where the `private-names` family does not report, matched against the whole path, the file name, and the path from any folder down. Every other family still reports there. |
| `max_command_chars` | positive integer | `65536` | longest shell command, in characters, that one scan accepts. For the hook it also bounds all command values of one tool input together. At most `1048576` (1 MiB); a larger value is a configuration error. |

A configuration that leaves no active rule is an error (`the configuration leaves no active rules`), whether it comes from an empty `families` list or from a `disable` list that names every rule. Block mode would otherwise allow everything. A configuration whose active rules include none with scope `text` is an error for `guardline scan` without `--shell` and for `guardline diff` (exit 2), because those commands judge text and would pass every file. This is what the pre-commit hooks run.

Input over a limit is not scanned. It yields one `guardline-input-too-large` finding, so oversize input is reported and never passes silently.

## The Private Terms File

The private terms file is plain text in UTF-8, a regular file of at most 1 MiB with at most 2000 terms of at most 500 characters each. Each line is one term. A blank line and a line that starts with `#` are skipped. A line that starts with `re:` is a regular expression, audited like a rule pattern; any other line is a literal term. Both match without regard to case, anywhere in the text. A line that cannot be used is an error that names the file and the line number and never the term. The hook protects the file from edits by the agent, like its own configuration.

## Not a Key

There is no key for `--allow-fenced-attribution` or `--allow-session-link-field`. Both exceptions to the attribution rules, quoting inside a fenced code block and a `session-link:` provenance field, are per run switches on purpose. See [quote third party attribution](../how-to-guides/quote-third-party-attribution.md).

## Example `guardline.toml`

```toml
mode = "block"
disable = ["token-hex-run-near-keyword"]
rule_files = ["rules/team.toml"]
exclude = ["*.lock", "tests/fixtures/*"]
max_text_chars = 2097152
optional_families = ["house", "private-names"]
private_terms_required = true
private_names_allow = ["LICENSE"]
```

## Example `pyproject.toml`

```toml
[tool.guardline]
mode = "report"
disable = ["attribution-robot-byline"]
```
