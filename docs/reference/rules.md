# Rules

This page lists all 53 built-in rules, grouped by family: 9 attribution rules, 15 environment dump rules and 29 token-shaped value rules. Each row gives the rule id, which you use to disable it, the scope that says how it is applied, and what it catches. The authoritative definition of a rule is its entry in the rule files under `guardline/data/rules/`, and each entry carries the two examples that the tests run. Fields are explained in the [rule file format](rule-file-format.md).

A finding carries the rule id and a position and never the matched text. All patterns are heuristics; the [security model](../explanation/security-model.md) lists what they miss.

## Attribution

Attribution rules judge authored text: commit messages, pull request bodies, files and message fields. The agent and vendor names the trailer and footer rules recognise are Claude, Anthropic, Codex, OpenAI, ChatGPT, GPT followed by a digit, Copilot, Cursor, Devin, Gemini, Aider, Windsurf, Grok, Kiro, Cline, Google Jules, "Jules agent", "Jules bot", "Jules AI", "AI assistant", "AI agent" and LLM, matched as whole words. A bare first name such as Jules is not matched, so a person with that name is not a finding. White space is allowed between a trailer keyword and its colon. A trailer names an agent only in its name part, so a person's address at a vendor domain is not a trailer naming the vendor. A footer must open its line or follow the end of a sentence, so a technical mention inside a sentence ("files created by a tool") is not attribution.

| rule id | scope | what it catches |
| --- | --- | --- |
| `attribution-co-author-trailer` | text | A Co-Authored-By trailer whose name part names a coding agent or its vendor. |
| `attribution-assisted-by-trailer` | text | An Assisted-By or Generated-By trailer whose name part names a coding agent or its vendor. |
| `attribution-generated-with-footer` | text | A generated with, created by or written by footer or byline that names a coding agent. |
| `attribution-vendor-noreply-address` | text | A vendor noreply address, as used for an agent author identity. |
| `attribution-vendor-bot-noreply-address` | text | A GitHub bot noreply address for a coding agent account. |
| `attribution-session-permalink` | text | A link back to an agent chat or session transcript. |
| `attribution-session-trailer` | text | A session trailer line that carries an agent session reference. |
| `attribution-product-link` | text | A link whose text names an agent product and whose host is the vendor or the vendor's own repository landing page. |
| `attribution-robot-byline` | text | A robot emoji used as an authorship mark. |

The two trailer rules read the name part up to the first quote or backtick, then allow one closing quote before the agent name, so a quoted trailer (`"Co-Authored-By: Name"`) is still found and a scan of a long run of quotes stays fast. A quote or backtick inside the name part, as in `Dana's Claude`, ends the match. The footer rule skips its leading punctuation without backtracking.

The product link rule decides by host. A link to an issue, pull request, release or documentation path in a vendor's repository, and a link to a third party's page that merely names the product, are citations and pass. The `--allow-fenced-attribution` switch affects only this family.

## Env-Dump

Environment dump rules judge shell commands, one simple command at a time, after the splitter has looked through pipes, `&&`, `;`, newlines, subshells, `$(...)`, backticks, heredocs (a `<<` on a line that holds `((`, `${` or `$[` is a shift or a default and opens none; a line ending in `|` or `|&` hands its body to a shell named on the line after the body), here-strings and wrappers: `bash -c` and the other shells, `eval`, `env VAR=val cmd`, `env -S`, `sudo`, `doas`, `command`, `exec`, `nohup`, `time`, `nice`, `timeout`, `stdbuf`, `unbuffer`, `caffeinate`, `script`, `watch`, `xargs`, `find -exec`, `ssh host cmd`, `docker` and `podman` `exec` and `run`, `docker compose exec`, `kubectl exec --`, `op run --`, `aws-vault exec --` and `chamber exec --`, the `run` subcommand of `doppler`, `infisical`, `dotenvx`, `uv`, `poetry` and `pipenv` (and `--command` for the first three), `runuser`, `pkexec`, `arch`, `nsenter`, `systemd-run`, `sandbox-exec`, `firejail` and the `coproc` keyword. A shell's `-c` is a flag, so options after it (`bash -c -- env`, `bash -eo pipefail -c env`) do not hide the command string.

| rule id | scope | what it catches |
| --- | --- | --- |
| `env-dump-env-no-command` | args | env with no command to run prints the whole environment. |
| `env-dump-printenv` | args | printenv prints environment values, with or without a name. |
| `env-dump-set-bare` | args | set with no arguments prints every shell variable. |
| `env-dump-export-listing` | args | export with no name, or export -p, lists every exported variable. |
| `env-dump-declare-print` | args | declare, typeset, readonly or local with -p prints variable definitions. |
| `env-dump-declare-no-name` | args | declare or typeset with only attribute flags lists variables. |
| `env-dump-readonly-no-name` | args | readonly or local with no name lists variables. |
| `env-dump-launchctl-print` | args | launchctl print, getenv, export, procinfo and dumpstate print launchd state and environment. |
| `env-dump-systemctl-show-environment` | args | systemctl show-environment prints the environment of the systemd manager. |
| `env-dump-ps-environment-flag` | args | ps with -E in an option cluster prints each process environment. |
| `env-dump-ps-bsd-environment-word` | args | ps with a BSD style option word containing e (ps e, ps eww, ps aux e) prints each process environment. |
| `env-dump-proc-environ` | word | A reference to /proc/PID/environ, as an argument or a redirect target. |
| `env-dump-docker-inspect` | args | docker or podman inspect prints Env, unless a narrow format template selects neither Env, Config nor the whole object. |
| `env-dump-security-print-secret` | args | security find-generic-password or find-internet-password with -w or -g prints the secret. |
| `env-dump-security-dump-keychain` | args | security dump-keychain with -d prints secrets. |

On macOS `ps -e` is the same as `-A` (every process) and does not print environments, so `ps -e` and `ps -eo pid,command` pass, while `ps -E`, `ps e` and `ps eww` are findings. A command whose quotes are unbalanced is split leniently so that a broken quote cannot hide a command.

## Token

Token-shaped rules judge text, and also the whole text of a shell command, so a secret passed as an argument is found. A finding names the rule, which is the kind of value, and the position.

| rule id | scope | what it catches |
| --- | --- | --- |
| `token-private-key-block` | text | The header line of a PEM or PGP private key block. |
| `token-aws-access-key-id` | text | An AWS access key id (AKIA, ASIA or ABIA prefix). |
| `token-github-fine-grained-pat` | text | A GitHub fine-grained personal access token. |
| `token-github-token` | text | A GitHub personal, OAuth, user, server or refresh token. |
| `token-slack-token` | text | A Slack bot, app, user or refresh token. |
| `token-sk-style-key` | text | An sk- style API key (several providers use this prefix). |
| `token-google-api-key` | text | A Google API key. |
| `token-stripe-live-key` | text | A Stripe live secret or restricted key. |
| `token-gitlab-pat` | text | A GitLab personal access token. |
| `token-npm-token` | text | An npm access token. |
| `token-pypi-token` | text | A PyPI upload token. |
| `token-azure-storage-account-key` | text | An Azure storage connection string account key. |
| `token-huggingface-token` | text | A Hugging Face user access token. |
| `token-slack-app-token` | text | A Slack app level token. |
| `token-sendgrid-api-key` | text | A SendGrid API key. |
| `token-slack-webhook-url` | text | A Slack incoming webhook URL, whose path is the credential. |
| `token-google-oauth-client-secret` | text | A Google OAuth client secret. |
| `token-google-oauth-access-token` | text | A Google OAuth access token. |
| `token-digitalocean-token` | text | A DigitalOcean personal access, OAuth or refresh token. |
| `token-shopify-token` | text | A Shopify access token or shared secret. |
| `token-docker-hub-token` | text | A Docker Hub personal or organization access token. |
| `token-stripe-webhook-secret` | text | A Stripe webhook signing secret. |
| `token-jwt` | text | A JSON web token: three dot separated base64url segments, the first starting with eyJ. |
| `token-bearer-token` | text | A Bearer credential of twenty or more token characters. |
| `token-generic-assignment` | text | A key, token, secret or password name assigned a literal of sixteen or more token characters. |
| `token-typed-assignment` | text | A key, token, secret or password name with a type annotation and a literal credential. |
| `token-backtick-assignment` | text | A key, token, secret or password name assigned a backtick literal credential. |
| `token-hex-run-near-keyword` | text | A hexadecimal run of thirty-two or more characters directly after the word key, token, secret or password. |
| `token-base64-run-near-keyword` | text | A mixed case base64 run of forty or more characters assigned to a name ending in key, token or secret. |

Prefix rules start at a token boundary and cap the length of the run they read, which keeps scan time linear. The generic assignment rule ignores some dotted identifier chains (`settings.env.api_key`) and a `secret://` reference, while dotted password and secret assignments remain findings. Two public reference shapes are exempt: a copy key under exactly `data-copy-key`, `titleKey` or `textKey` in the `pages` or `global` namespace (`data-copy-key` also as a quoted object property), and a lowercase CSS variable under the bare name `token`. A third shape is a piece key of the payload-cms content contract: the value of a JSON property spelled exactly `"key"`, when the text is a `.json` file directly inside a folder named `content`, and the value is two to twelve dotted words (`benefits.win.how.1.title`). The same key in any other file, under any other name, or written through an agent hook (whose text names no file) remains a finding. A value is exempt only if every word is all letters or all digits. Value shape alone proves nothing, so other names, namespaces and password or secret assignments remain findings, and type annotations still do not prove a value is public. The separate typed assignment pattern covers a limited bounded syntax and does not parse or inspect complete object initializers; it can miss values outside that syntax or after an earlier matching literal.

## Optional Families

Two more families ship in the package and are off until a project switches them on, with `optional_families` in the configuration or `--optional-family NAME` on the command line. They are not counted among the built-in rules above, and with neither switched on no verdict changes. [Use the House Rules](../how-to-guides/use-the-house-rules.md) and [Check for Private Names](../how-to-guides/check-for-private-names.md) show how to switch each one on.

### House

House rules judge text: commit messages, pull request bodies, added lines and message fields, and the whole text of a shell command. They are the rules several projects used to copy as a rule file of their own.

| rule id | scope | what it catches |
| --- | --- | --- |
| `house-em-dash` | text | An em dash used as punctuation in authored text; use a comma, period, colon, semicolon or parentheses. |
| `house-en-dash` | text | An en dash used as punctuation or in a range; use a comma, a colon, or the word to. |
| `house-co-author-trailer` | text | A co-author trailer from any author, for a repository that forbids attribution of any kind. |
| `house-supabase-secret-key` | text | A Supabase secret key literal, wherever it appears, including straight inside a call. |
| `house-codex-task-link` | text | A link back to a Codex task, which is a link back to an agent session. |

The family has no rule for a hyphen used as a dash, spaced or doubled. A rule is one pattern over text with no knowledge of the file type or of where prose ends and code begins, and the same characters are a command option, the end of options, a list marker, a table rule, a YAML item and a subtraction. No pattern separates those from punctuation, so the rule would fire on ordinary code and commands. Writing style inside files belongs to a prose linter.

### Private-Names

Private-names rules judge text for a home folder path with a user name in it. The package ships these four shapes and no terms: it knows no name, no project and no code. A project's own terms are read at run time from a private terms file kept outside the repository, and each term becomes a rule named `private-names-term-N`, where N is the line of the terms file it came from. A finding names the file, the position and that id, and never the term.

| rule id | scope | what it catches |
| --- | --- | --- |
| `private-names-home-path-macos` | text | A macOS home folder path with a user name in it; write the path from the repository root or with a placeholder. |
| `private-names-home-path-linux` | text | A Linux home folder path with a user name in it; write the path from the repository root or with a placeholder. |
| `private-names-home-path-windows` | text | A Windows home folder path with a user name in it; write the path from the repository root or with a placeholder. |
| `private-names-file-address` | text | A file address that points into a home folder; link to the file from the repository root. |

The macOS and Linux shapes match only where the path starts: after a space, a quote, a colon, an equals sign or the start of a line. A folder of that name deeper in a path, as in a source tree or a web address, is not a home folder and is not a finding. A web route that begins with the Linux home folder name does match; disable `private-names-home-path-linux` or list the file in `private_names_allow` where that happens.

## Engine Findings

These findings come from the engine, not from a rule file, and cannot be disabled. They carry the family `engine`.

| id | meaning |
| --- | --- |
| `guardline-input-too-large` | the input is longer than the configured limit and was not scanned. The hook's deny reason repeats the finding's description, so it says which limit was hit. In the hook it is also raised when the string values and dictionary keys of one tool input together, or its command values together, exceed the limit |
| `guardline-findings-truncated` | more than 1000 findings; the rest are not listed |
| `guardline-command-too-complex` | a shell command hit a parser limit (more than 100000 words across everything nested in it, nesting deeper than 8, or more than 5000 commands), or a tool input nests deeper than 16 levels or holds more than 2000 strings or more than 2000 dictionary keys, so what was found is incomplete |
| `guardline-config-edit` | the hook saw a command that changes guardline's settings (`guardline config set`, `rules off`, `init`, `ui` and the like), or a Write, Edit or MultiEdit to `guardline.toml`, to a pyproject.toml that holds or receives a `[tool.guardline]` table, or to the hook's own `--config` file, a `--rules` file or a rule file named by that config's `rule_files`; allowed only by `--allow-config-edit` |
| `guardline-file-skipped` | a directory scan met a symbolic link or special file and did not read it |
| `guardline-body-file-unread` | a publishing command names a message file, such as `git commit -F FILE` or `gh pr create --body-file FILE`, and the file could not be read safely, so its text was not judged. The description says why: the file does not exist, is not a regular file, is a symbolic link, is larger than 1 MiB, has a path or a folder that is worked out when the command runs, is standard input that the command line does not show, is written by the same command, or is one of more than 8. Raised by the hook and by `scan_payload`, and by `scan_command` when it is given a folder |
