# CLI

This page lists every subcommand, option and exit status of the `guardline` command. For a walk through the common ones see [getting started](../tutorials/getting-started.md).

## Synopsis

```text
guardline [--version] <command> [options]
```

Commands: `hook`, `scan`, `diff`, `ci`, `github-event`, `rules`, `init`, `config`, `ui` and `macbolt`.

## Exit Statuses

| status | meaning |
| --- | --- |
| 0 | clean, or report mode, or a hook that allowed the call or denied it with JSON |
| 1 | block mode found something (`scan`, `diff`, `ci`), `github-event` found something, `rules check` found a problem, or you declined the confirmation of `init` |
| 2 | a usage, configuration or rule file error; for `ci` and `github-event`, also an event that cannot be read or a commit range that cannot be resolved; for `hook --deny-with exit-code`, a deny |

The `hook` command never blocks with exit 1, because a runtime treats exit 1 as a non-blocking error. See [hook protocol](hook-protocol.md).

## Common Options

These options are accepted by `hook`, `scan`, `diff`, `ci`, `rules` and `config`. They go before the action of `rules` and `config`, as in `guardline config --no-config show`. `github-event` takes `--config`, `--no-config`, `--disable` and `--rules` only, and has its own `--families`.

| option | meaning |
| --- | --- |
| `--config PATH` | read this `guardline.toml`, or the `[tool.guardline]` table when the file is named `pyproject.toml` |
| `--no-config` | ignore every configuration file |
| `--mode report` or `--mode block` | `report` prints findings and exits 0; `block` exits 1 on any finding. Default: the configured mode, else `block` |
| `--disable RULE_ID` | turn a rule off; repeatable; an unknown id is an error |
| `--rules FILE` | load an extra rule file; repeatable |
| `--family NAME` | run only rules of this family; repeatable; overrides the configured `families` |
| `--optional-family NAME` | switch on an optional rule family, `house` or `private-names`; repeatable; adds to the configured `optional_families`; an unknown name is an error |
| `--allow-fenced-attribution` | do not report attribution inside a closed fenced code block |
| `--allow-session-link-field` | allow a session link as the whole value of a `session-link:` key line; when the file is known it must be Markdown inside a `docs` or `local` folder |

Option names must be written in full: every parser is created with abbreviations off, so `--mod` is a usage error rather than `--mode`. A file name that looks like an option cannot change a scan when it follows `--`, which the pre-commit hooks pass.

## Guardline Hook

```text
guardline hook [common options] [--deny-with json|exit-code]
```

Reads one tool call payload on standard input and judges it. The hook never discovers configuration: it reads a configuration file only when `--config PATH` names one, so a file the agent writes into the project cannot change it. `--deny-with json` (the default) writes a JSON deny decision to standard output and exits 0. `--deny-with exit-code` writes the reason to standard error and exits 2. `--allow-config-edit` lets the agent write Guardline configuration files; without it a command that changes guardline's settings (`guardline config set`, `add`, `remove` or `unset`, `guardline rules on` or `off`, `guardline init` and `guardline ui`) is denied, and so is a Write, Edit or MultiEdit to `guardline.toml`, to a pyproject.toml with a `[tool.guardline]` table, or to the hook's own `--config` file, `--rules` file or a rule file named by that config's `rule_files` is denied. Empty input, a payload that is not JSON, invalid bytes, a configuration error or a crash blocks the call in block mode and is only printed in report mode. A message file that a publishing command names, as in `git commit -F FILE` or `gh pr create --body-file FILE`, is read and judged like the command's own text, and a file that cannot be read safely blocks the call; see [hook protocol](hook-protocol.md#message-files).

## Guardline Scan

```text
guardline scan [common options] [--format text|json] [--shell] [--no-stdin] [--commit-msg] [--] [PATH ...]
```

Scans files, directories and standard input. With no path, or with `-`, it reads standard input and calls the source `<stdin>`; `--no-stdin` turns that off, so `-` is a file name and no path scans nothing. A directory is walked recursively and `.git` is the only directory never entered; `node_modules`, virtual environments and the like are scanned unless the configured `exclude` globs skip them. Binary files are scanned too, with NUL characters removed. A symbolic link or special file found in a directory walk is not read; it is reported as a `guardline-file-skipped` finding, so in block mode it fails the run. A file named on the command line is always read, even if it is a link.

| option | meaning |
| --- | --- |
| `--format text` | one line per finding: `source:line:column: rule [family] description` (default) |
| `--format json` | one JSON document: `version`, `mode`, `blocked` and `findings` |
| `--no-stdin` | treat `-` as a file name and never read standard input; the pre-commit hooks use it |
| `--shell` | treat the input as shell commands and run the command rules; without it only text rules run |
| `--commit-msg` | blank the diff git appends after the scissors line (`# ---- >8 ----`) of a commit message file, keeping line numbers; comment lines above it are scanned because git keeps them for `-m` and `-F` messages |

A file longer than `max_text_chars` is not read in full and yields a `guardline-input-too-large` finding. A file that cannot be read is an error (exit 2). Without `--shell`, a scan needs at least one active rule with scope `text`; when the families or `disable` list leave none (for example `families = ["env-dump"]`), the command stops with exit 2 instead of passing every file. `guardline diff` has the same check.

## Guardline Diff

```text
guardline diff [common options] [--staged] [--base REV] [--repo DIR] [--format text|json] [PATH ...]
```

Runs `git diff --no-ext-diff --no-textconv --no-relative --unified=0 --text --src-prefix=a/ --dst-prefix=b/` and scans only the added lines. External diff programs and `textconv` filters are switched off, because a filter can rewrite the text git shows and hide a match that the commit would publish. `--no-relative` keeps a global `diff.relative=true` from hiding changed files outside the directory the command runs in. The two prefix options keep a global `diff.mnemonicPrefix=true` from changing the path that a finding reports (`i/settings.py` for `settings.py`). Git's output is decoded as UTF-8 with invalid bytes replaced, so a Latin-1 byte in a file cannot crash the command. Findings are reported at the line numbers of the new file. `--staged` diffs the index, `--base REV` compares against a revision (a value starting with a dash is refused), `--repo DIR` names the repository (default: the current directory), and the paths limit the files. The command runs `git` with an argument list and never contacts a remote.

A file that matches a configured `exclude` glob is skipped, as `guardline scan` skips it, so one list serves the pre-commit hook and the CI job. The glob is matched against the path from the top of the repository and against the file name. Exclusions written as git pathspecs on the command line, such as `':(exclude)vendor'`, still work, and a file is skipped when either one names it. `--no-config` leaves only the command line.

## Guardline CI

```text
guardline ci [common options] [--base REV] [--head REV] [--default-ref REF] [--repo DIR] [--format text|json] [PATH ...]
```

Runs the two scans a CI job makes on a pull request or a push, over one commit range: the lines the range adds, as `guardline diff` scans them (with the configured `exclude` globs and any pathspecs), and then every commit message of the range. Each commit message is scanned on its own and whole, and a finding in one names it as `commit` and the first 12 characters of its id. Nothing is cut at a scissors line, because a stored message is published as it is. `--allow-fenced-attribution` and `--allow-session-link-field` apply to the added lines only and never to a commit message.

| option | meaning |
| --- | --- |
| `--base REV` | the commit the run compares against. Default: the base the event file names (`pull_request.base.sha`, else `before`) when `GITHUB_EVENT_PATH` is set, else none |
| `--head REV` | the commit the run ends at. Default: `HEAD` |
| `--default-ref REF` | the branch to compare against when there is no base. Default: `origin/main` |
| `--repo DIR` | the repository. Default: the current directory |
| `--format text` or `--format json` | as for `scan` |

The base is resolved in this order. A base that names a commit is used as it is. No base, an empty base or an all-zero id (what a push that creates a branch sends) falls back to the merge base of `--default-ref` and the head, so the run covers the commits that are not on the default branch. When that branch does not exist in the checkout, shares no history with the head, or already holds the head, the run covers the whole history of the head: every tracked line counts as added and every commit message is scanned.

The command exits 2, and reports nothing as clean, when the base or the head names no commit in the repository, when a revision starts with a dash, when the event file cannot be read, and when the repository is a shallow clone, because a shallow history can silently lack commits of the range. In GitHub Actions, check out with `fetch-depth: 0`. The command never fetches: it runs `git` with an argument list and never contacts a remote.

## Guardline GitHub Event

```text
guardline github-event [--event-file PATH] [--event-name NAME] [--families NAMES] [--repo DIR] [--format text|json] [--config PATH] [--no-config] [--disable RULE_ID] [--rules FILE]
```

Reads the event GitHub Actions hands a job and judges the text a person or an agent typed on GitHub. Any finding exits 1: the command has no report mode and ignores the configured `mode`.

| event | what is judged |
| --- | --- |
| `pull_request` | the title, the body, and each commit message from `pull_request.base.sha` to `pull_request.head.sha`, read with git |
| `push` | each commit message from `before` to `after`, read with git. A push with no base (a new branch or tag) and a forced push have no range to read, so the commits the event lists as new to the repository are judged from the event itself. A push that deletes a branch judges nothing |
| `issue_comment`, `pull_request_review_comment` | the comment body |
| `pull_request_review` | the review body |
| `issues` | the title and the body |

| option | meaning |
| --- | --- |
| `--event-file PATH` | the event, a JSON file. Default: the file `GITHUB_EVENT_PATH` names |
| `--event-name NAME` | the event name. Default: `GITHUB_EVENT_NAME` |
| `--families NAMES` | comma separated families to run, or `all` for every active family. Default: `attribution` |
| `--repo DIR` | the repository, read for commit messages and searched for configuration. Default: the current directory |
| `--format text` or `--format json` | as for `scan`; the source of a finding is the place, such as `pull_request.title`, `pull_request.body`, `issue_comment.body` or `commit 1a2b3c4d5e6f` |

In a title, a body or a comment, text inside a closed fenced code block is quoted, not authored, so the attribution family skips it. A fence opens on three or more backticks or tildes and closes on a line of the same character, at least as long, with nothing after it, inside the same block quote or list item. A fence that never closes, or whose block quote or list item ends first, exempts nothing. Every other family judges the whole text, because a credential inside a code block is still published. A commit message gets no such exception, and a `session-link:` line is a finding everywhere.

With text output the command also writes one line to standard error that counts the places it judged, the address of the comment when a finding is in one, and, inside GitHub Actions, one `::error` annotation per finding. No output ever holds the matched text.

The command exits 2, and reports nothing as clean, when there is no event file, when the file is not a JSON object of at most 32 MiB, when the event is not one of the six above, when the event lacks the object or the commit ids it must have, when a title or body is not text, and when the commit range cannot be resolved (see `guardline ci` for the shallow clone rule). Comment, review and issue events never read the repository, so they need no checkout. Run them in a workflow of their own: see [check GitHub events](../how-to-guides/check-github-events.md).

## Guardline Rules List

```text
guardline rules list [common options] [--format text|json]
```

Lists the active rules after configuration and disables. Text output is one tab separated line per rule: id, family, scope, description. JSON output is a list of objects with `id`, `family`, `scope`, `description` and `builtin`.

## Guardline Rules Check

```text
guardline rules check [FILE ...]
```

With no file, validates the built-in rules and runs their examples. With `--optional-family NAME` before `check`, as in `guardline rules --optional-family house check`, the packaged rules of that family are validated too. With files, loads them, validates every rule and runs each rule's examples against the built-in rules plus the file. Exits 0 and prints `ok: N rule(s) validated` when every rule fires on its fire example and stays quiet on its look-alike example. Otherwise it prints each problem on standard error and exits 1. A file that fails validation exits 2. Messages never quote an example. For rule files named on the command line it also prints `warning: rule ID: pattern has an unbounded repeat` on standard error for each pattern or `unless` expression that holds an unbounded repeat the loader accepted; a warning does not change the exit status.

## Guardline Rules Explain

```text
guardline rules [common options] explain RULE_ID [RULE_ID ...]
```

Prints what each rule catches, its family, whether it judges text or shell commands, and whether the configuration has it on. A rule of an optional family that is off can be explained too. An unknown id exits 2.

## Guardline Rules On and Off

```text
guardline rules [--config PATH] on RULE_ID [RULE_ID ...] [--dry-run]
guardline rules [--config PATH] off RULE_ID [RULE_ID ...] [--dry-run]
```

Removes ids from the `disable` list of the configuration file, or adds them. An id that names no rule of the configuration exits 2. The file is found and written as `guardline config set` does it.

## Guardline Init

```text
guardline init [--mode block|report] [--families NAMES] [--target guardline.toml|pyproject.toml] [--hook claude-code|pre-commit|none] [--yes] [--force]
```

Chooses the settings and writes the configuration file in the current directory. Without flags it asks four questions in this order, and an answer given by a flag is not asked again. Standard input must be available for the questions: when it runs out, the command stops with exit 2 and writes nothing.

1. Target file. Asked only when a `pyproject.toml` exists in the current directory. The default is `pyproject.toml`, which gets a `[tool.guardline]` table appended; without one the file is `guardline.toml`.
2. Mode. `block` (the default) or `report`, each explained in one line.
3. Families. A comma separated list of `attribution`, `env-dump` and `token`, or `all` (the default). When every family is chosen the `families` key is left out, so a family added in a later release is not excluded by accident.
4. Setup snippets. `claude-code`, `pre-commit`, `both` or `none` (the default).

When the chosen families include no rule that judges text (`env-dump` alone) and the `pre-commit` snippet is chosen, `init` prints a warning after the snippet, because the pre-commit hooks scan file text and would stop with a configuration error.

Then it prints a unified diff of the change and asks `Write this? [y/N]`. Answering anything but `y` or `yes` writes nothing and exits 1.

| option | meaning |
| --- | --- |
| `--mode MODE` | `block` or `report`; skips the mode question |
| `--families NAMES` | comma separated families, or `all`; an unknown family is an error |
| `--target FILE` | `guardline.toml` or `pyproject.toml`; a `pyproject.toml` target must already exist and must be valid TOML |
| `--hook NAME` | print a setup snippet after writing: `claude-code` or `pre-commit`; repeatable; `none` prints nothing and cannot be combined with another value |
| `--yes` | accept the default for every question not given by a flag, and skip the confirmation |
| `--force` | replace an existing `guardline.toml`, or an existing `[tool.guardline]` table |

Without `--force`, an existing `guardline.toml` or an existing `[tool.guardline]` table is an error (exit 2) and nothing is written. A target that cannot be read as UTF-8 text is an error (exit 2) with or without `--force`, and nothing is written. Two cases are errors even with `--force`: a `pyproject.toml` target while a `guardline.toml` sits in the same directory, because that file takes precedence and would hide the new table, and a `pyproject.toml` whose `guardline` table is defined in a way that cannot be rewritten safely, such as dotted keys under `[tool]`. The new file text is parsed again before it is written, so the file always loads.

The write itself is careful. A target that is a symbolic link, even a dangling one, is an error (exit 2) and nothing is written, with or without `--force`. A new file is created exclusively and without following a link, so a file or link that appears while the confirmation is open makes the write fail instead of replacing it. An existing file is read again just before the write and compared with the text the diff was built from; if it changed, nothing is written. The replacement goes through a temporary file in the same directory and keeps the original file's permissions.

The `claude-code` snippet is the `PreToolUse` settings entry for `guardline hook --config ABSOLUTE_PATH`. The hook never searches for configuration, so the snippet names the file you just wrote. The path of the `guardline` command is the one that is running, or the one found on `PATH`; when neither is found the snippet uses the bare name and says so. The `pre-commit` snippet pins `rev` to the tag of the running release (`v0.1.0` for version 0.1.0), never to a branch. It adds `args: [--mode, report, --]` to both hooks when the mode is `report`, because the hook entries pass `--mode block` themselves and the last `--mode` wins. The trailing `--` is kept because `args` replaces the hook's own `args`, which is `--`.

## Guardline Config Show

```text
guardline config [common options] show [--format text|json]
```

Prints the effective configuration, after the common options are applied: the file the settings came from (or `none (built-in defaults)`, or `none (--no-config)`), the mode and where it came from (`config file`, `--mode` or `default`), the families that have at least one active rule, the disabled rule ids, extra rule files, exclude globs and the number of active rules. A family named in the configuration or by `--family` that matches no active rule is an error (exit 2) here and in every other command, because a misspelled family would otherwise turn every rule off. `--format json` prints the same facts as one document with the keys `source`, `mode`, `mode_source`, `families`, `disabled_rules`, `rule_files`, `exclude` and `active_rules`.

`config show` describes what `scan`, `diff` and `ci` use. The agent hook reads only the file named by its own `--config` option, so check it with `guardline config --config PATH show`.

## Guardline Config Set, Add, Remove and Unset

```text
guardline config [--config PATH] set KEY VALUE [VALUE ...] [--dry-run]
guardline config [--config PATH] add KEY VALUE [VALUE ...] [--dry-run]
guardline config [--config PATH] remove KEY VALUE [VALUE ...] [--dry-run]
guardline config [--config PATH] unset KEY [--dry-run]
```

Changes one key of the configuration file, prints the change as a unified diff and writes it. `set` replaces a value, and a list with all the values given. `add` and `remove` change a list. `unset` takes the key out, which goes back to its default. `KEY` is any key of the [configuration reference](configuration.md).

The file is the one the other commands find, or the one `--config` names. With none, a `guardline.toml` is created at the top of the repository. Other keys keep their text and comments; a comment inside a list that changes is lost. The new configuration is loaded before it is written, so a change that guardline would refuse, such as an unknown rule id or a family that does not exist, exits 2 and writes nothing. Removing the last entry of `families` exits 2, because an absent list means every family. The write has the same protections as `guardline init`: no symbolic links, and no write over a file that changed meanwhile.

| option | meaning |
| --- | --- |
| `--dry-run` | print the change and write nothing |

The hook denies an agent that runs any of these commands. See the [security model](../explanation/security-model.md#protecting-the-configuration).

## Guardline UI

```text
guardline ui [--repo DIR] [--config PATH] [--port PORT] [--no-open]
```

Starts a page on this computer, prints its address and opens it in the browser. The page changes the mode, the rule families, single rules and the skipped files, checks a text or a command that you paste, checks the project's files, and shows the setup text for Claude Code and pre-commit. It stops with its Stop Guardline button, with Control-C, or after 30 minutes without use. The exit status is 0, or 2 when the configuration cannot be read or the port is taken.

| option | meaning |
| --- | --- |
| `--repo DIR` | the project folder. Default: the current directory |
| `--config PATH` | edit this file. Default: the one the other commands find |
| `--port PORT` | the port to listen on. Default: any free one |
| `--no-open` | print the address and do not open a browser |

Check Project reads the files git tracks or would add, without the skipped ones, up to 5000 files and 30 seconds, and says so when it stopped early. Without git it reads every file outside `.git`, `node_modules`, `.venv`, `venv` and `__pycache__`. It skips a symbolic link and counts it as not checked. `guardline scan` has no such bounds.

## Guardline MacBolt

```text
guardline macbolt [--remove] [--apply]
```

Adds a Guardline group to the commands of MacBolt, a Mac app that runs saved commands in the project you choose. Without `--apply` it prints the change and writes nothing.

| option | meaning |
| --- | --- |
| `--apply` | make the change |
| `--remove` | take the group out again; combine with `--apply` |

The group opens the settings page, checks every tracked file, the changes not committed yet or the staged ones, and shows or chooses the project's settings. None of its commands turns a rule off.

The file is `commands.json` in `~/Library/Application Support/MacBolt`, or in the folder the `BOLT_DATA_DIR` variable names, as for MacBolt itself. The group carries `"managedBy": "guardline"`, and only an entry with that key is replaced or removed. The text of every other entry stays as it is. Before each write the file is copied beside itself as `commands.json.before-guardline-` with the date and time.

The command exits 2 and writes nothing when the file does not exist (open MacBolt once first), is not a list, is a symbolic link, has Windows line endings, or holds a group named Guardline that guardline did not make.

## Version

```text
guardline --version
```

Prints `guardline` and the package version.
