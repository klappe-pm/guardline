# Scan in CI

This guide runs Guardline in a CI job so a pull request that adds a credential or an attribution line fails the build. The command needs no network and no services. The commands below work in any system that can run a command. To check what people type on GitHub itself (a pull request body, a comment), see [check GitHub events](check-github-events.md).

## One Command for a Pull Request or a Push

`guardline ci` does the two scans a CI job needs: the lines the commit range adds, and each commit message of the range.

```bash
guardline ci --repo /path/to/checkout --base "$BASE"
```

Pass the base commit your CI system gives you. In GitHub Actions leave `--base` out: the command reads it from the event file. A missing or all-zero base (a push that creates a branch) falls back to the commits that are not on `origin/main`, and `--default-ref` names another branch. The checkout must hold the full history (`fetch-depth: 0` in `actions/checkout`); a shallow clone is an error, not a pass. Files that match `exclude` in the configuration are skipped, so the list your pre-commit hook uses serves CI too.

## Scan the Work Tree

```bash
guardline scan /path/to/checkout
```

The command walks the directory and enters every subdirectory except `.git`, so `node_modules` and virtual environments are scanned too; list them in `exclude` in the configuration if you do not want that. Binary files are scanned with NUL characters removed. A symbolic link is not read and is reported as a `guardline-file-skipped` finding, which fails the run in block mode. The command exits 1 if any finding is reported. Use `--format json` for a machine readable report.

## Scan Only What a Pull Request Adds

`guardline diff` scans only the lines a diff adds, so existing content is not reported again. Compare against the merge base:

```bash
guardline diff --repo /path/to/checkout --base origin/main
```

Findings are reported at the line numbers of the new file. Add `--staged` to scan the index instead, and a path list after the options to limit the files.

## Scan Commit Messages

`guardline ci` scans each message on its own and names the commit of a finding. Without it, write the messages to a file and scan it. Do not add `--commit-msg` to that scan: it blanks everything below a scissors line, so one message could hide the ones after it.

```bash
git -C /path/to/checkout log --format=%B origin/main..HEAD > /path/to/messages.txt && guardline scan /path/to/messages.txt
```

## Scan Shell Scripts for Environment Dumps

Environment dump rules judge commands, not prose, so tell the scan to treat the files as shell:

```bash
guardline scan --shell /path/to/checkout/scripts
```

Expect some findings in scripts that legitimately print variables; disable those rules for the path in `guardline.toml` or exclude the files. See [disable a rule](disable-a-rule.md).

## Report First

Start with `--mode report`, which prints findings and exits 0, read the list, tune the configuration, then switch to the default block mode.
