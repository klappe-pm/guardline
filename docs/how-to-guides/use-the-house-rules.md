# Use the House Rules

This guide switches on the optional `house` family: five rules for a repository that bans long dashes, co-author trailers from anyone, Supabase secret keys and links back to an agent task. It replaces a copied rule file with one line of configuration. The rules are listed in the [rules reference](../reference/rules.md#house).

## Switch It On

Add one line to `guardline.toml`, or to the `[tool.guardline]` table of `pyproject.toml`:

```toml
optional_families = ["house"]
```

Check that the family is active:

```bash
guardline config show
```

The `families` line now lists `house` beside the built-in families. Every command that discovers the configuration uses it: `guardline scan`, `guardline diff` and the pre-commit hooks.

## Switch It On for One Command

The hook reads configuration only from an explicit `--config`, and a CI job may run without a configuration file. Both take the family as an option:

```bash
guardline hook --optional-family house
```

```bash
guardline diff --repo /path/to/checkout --base origin/main --optional-family house
```

## Remove the Copied Rule File

The family uses the same rule ids as the rule file that projects copied (`house-em-dash`, `house-en-dash` and the rest). Loading both is an error, not a silent double check: `id is already used by another rule`. Delete the copied file and take its `--rules` option out of the CI job and the pre-commit configuration in the same change.

A rule file of your own with other ids keeps working beside the family:

```bash
guardline scan --optional-family house --rules /path/to/team-rules.toml /path/to/checkout
```

## Turn One Rule Off

Each rule is disabled by id, like a built-in rule:

```toml
optional_families = ["house"]
disable = ["house-supabase-secret-key"]
```

## What It Does Not Check

The family judges commit and pull request text, added lines and command text. It has no rule for a hyphen used as a dash, and no rule for line length or heading case: a pattern cannot tell those from code, options, tables and YAML. Use a prose linter for writing style inside files.
