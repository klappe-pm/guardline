# Source Layout

This page maps the repository: each module of the `guardline` package and each test file, with the one job it has. Use it to find where a change belongs. For how the modules work together see [architecture](../explanation/architecture.md).

## Package

| path | job |
| --- | --- |
| `guardline/__init__.py` | public names and `__version__` |
| `guardline/__main__.py` | `python -m guardline` |
| `guardline/model.py` | `Rule` and `Finding`, the scopes and family names |
| `guardline/errors.py` | `GuardlineError`, `RuleError`, `ConfigError` |
| `guardline/audit.py` | the regular expression audit: which shapes make a pattern super linear, and the unbounded repeat warning |
| `guardline/rules.py` | parse, validate and verify rule files; the nested quantifier check; the built-in rule loader |
| `guardline/shell.py` | the shell command splitter and its wrapper handling |
| `guardline/engine.py` | `Scanner`: text, command and payload scanning, fenced code, limits |
| `guardline/fileio.py` | read a small configuration or rule file: regular files only, opened without blocking, capped at 1 MiB, through the vendored `read_regular`, with guardline's own refusals |
| `guardline/_safe_files.py` | the vendored Safe Files 0.2.1 copy (MIT), unchanged; see `vendored.json` |
| `guardline/bodyfiles.py` | find the message files a publishing command names and read each one safely |
| `guardline/optional.py` | the optional rule families and the private terms file |
| `guardline/config.py` | find and validate configuration, assemble the rule set and the scanner |
| `guardline/hook.py` | the agent runtime hook: payload in, decision out, fail closed |
| `guardline/diffscan.py` | run `git diff` and scan the added lines |
| `guardline/gitrange.py` | resolve the base and the head of a CI run to a commit range, and read each commit message |
| `guardline/cicheck.py` | `guardline ci`: the added lines and each commit message of a range, and the configured exclude list for a diff |
| `guardline/github_event.py` | `guardline github-event`: read the event, skip closed fences, judge each place |
| `guardline/initcmd.py` | `guardline init`: the questions, the config text, the diff and the setup snippets |
| `guardline/settings.py` | change one key of a configuration file and keep the rest: `config set`, `rules on`, and the page |
| `guardline/ui.py` | `guardline ui`: the local page's server, its session and its actions |
| `guardline/macbolt.py` | `guardline macbolt`: one group in MacBolt's commands file, with a backup |
| `guardline/_request_guards.py` | the vendored Request Guards 0.1.0 copy (MIT), unchanged; see `vendored.json` |
| `guardline/cli.py` | the `guardline` command, including `config show` |
| `guardline/py.typed` | marks the package as typed |
| `guardline/data/rules/` | the built-in rule files, see [package data](package-data.md) |
| `guardline/data/optional/` | the rule files of the optional families, off by default |
| `guardline/data/ui/` | the local page: its HTML, styles, color tokens and script |

## Repository Files

| path | job |
| --- | --- |
| `.pre-commit-hooks.yaml` | the hook ids other repositories consume |
| `pyproject.toml` | build, dependencies, console script, pytest, ruff and mypy configuration |
| `vendored.json` | each vendored copy: where it came from, its version, license and SHA-256 |
| `docs/` | the documentation, in one tree arranged by Diátaxis quadrant |
| `scripts/make-banner.py` | writes `.github/guardline-banner.svg`; needs `fonttools`, which the package does not |
| `requirements/` | the hash pinned build and test tools the release workflow installs, with the small `.in` files they are compiled from |
| `.github/` | the issue and pull request templates, the banner, the CI and release workflows, and the two reusable workflows other repositories call (`github-event.yml` and `github-event-comment.yml`) |
| `CHANGELOG.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`, `SUPPORT.md` | the community files |
| `tests/` | the test suite |

## Tests

| path | job |
| --- | --- |
| `tests/samples.py` | synthetic values assembled from fragments |
| `tests/helpers.py` | `assert_absent` and small helpers |
| `tests/test_rules.py` | the rule contract and the loader |
| `tests/test_engine.py` | scanner behavior |
| `tests/test_shell.py` | the shell splitter |
| `tests/test_hook.py` | the hook |
| `tests/test_cli.py` | the command line |
| `tests/test_config.py` | configuration |
| `tests/test_init.py` | `guardline init` and `guardline config show` |
| `tests/test_settings.py` | the commands that change settings, and the hook denying them to an agent |
| `tests/test_macbolt.py` | the MacBolt group: what is kept, the backup, and the files it refuses |
| `tests/test_ui.py` | the local page: who may use it, what it saves and what it never says |
| `tests/test_diff.py` | the diff scan |
| `tests/gitrepo.py` | throwaway git repositories for the tests that read commits |
| `tests/test_ci.py` | `guardline ci`, the commit range and the exclude list of a diff |
| `tests/test_github_event.py` | `guardline github-event` |
| `tests/test_reusable_workflows.py` | the two reusable workflows |
| `tests/test_consistency.py` | one verdict from every entry point |
| `tests/test_optional_families.py` | the `house` and `private-names` families, the private terms file and the allow list |
| `tests/test_vendored.py` | every vendored copy matches its recorded hash, and `fileio` keeps its own refusals |
| `tests/test_body_files.py` | message files: which arguments name one, safe reading, and the hook's verdicts |
| `tests/test_security.py` | leaks, timing, fail closed, known bypasses |
| `tests/test_docs.py` | documentation and repository conventions |
| `tests/test_docs_content.py` | the documentation matches the rules and the real output |
| `tests/test_self_scan.py` | Guardline finds nothing in its own repository |
| `tests/test_no_personal_terms.py` | no private term in a tracked file |
| `tests/test_release_workflow.py` | the release workflow, the lock files and the packaging metadata |
| `tests/test_review_fixes.py` | regressions from the hardening reviews |
| `tests/conftest.py` | the `repo_only` marker |
