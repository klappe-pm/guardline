# Check for Private Names

This guide switches on the optional `private-names` family, which fails a scan when text holds a home folder path or one of your own private terms: an owner's name, a client, an internal code. The package ships the path shapes and no terms. Your terms stay in a file outside the repository and are never printed.

## Switch On the Shapes

```toml
optional_families = ["private-names"]
```

With only this line, four rules run: a macOS, a Linux and a Windows home folder path with a user name in it, and a file address that points into a home folder. They are listed in the [rules reference](../reference/rules.md#private-names).

## Add Your Own Terms

Write the terms to a file outside the repository, one per line. A line that starts with `#` is a comment, and a line that starts with `re:` is a regular expression:

```text
# people and clients
example person
example-client
re:\bEX-[0-9]{3,6}\b
```

Name the file with an environment variable, so no machine path is written into the repository:

```bash
GUARDLINE_PRIVATE_TERMS_FILE=/path/outside/the/repository/terms.txt guardline scan /path/to/checkout
```

A finding names the file, the position and a rule id such as `private-names-term-3`, where 3 is the line of the terms file. The term is never printed, so the output is safe to paste into a public issue or a CI log. Open your terms file at that line to see which term matched.

The file must stay outside the repository being checked; a terms file inside it is an error, so the terms cannot be committed by accident. The configuration key `private_terms_file` can name the file instead of the variable, and the variable wins when both are set.

## Fail When the Terms Are Missing

Without a terms file the family runs its shapes and passes everything else. For a release check, where a missing file must not look like a clean result, require it:

```toml
optional_families = ["private-names"]
private_terms_required = true
```

Now a run with no terms file stops with exit 2 and the hook denies the call. A file that is named and cannot be read is always an error, with or without this key.

## Allow a File

Some files must carry a name: a license, the package metadata. List them by path, and the family stays quiet there while every other family still reports:

```toml
optional_families = ["private-names"]
private_names_allow = ["LICENSE", "pyproject.toml"]
```

A pattern is matched against the whole path, the file name, and the path from any folder down.

## Use It in the Hook and in CI

```bash
guardline hook --config /path/outside/the/project/guardline.toml
```

The hook reads the variable from its own environment, and it protects the terms file from edits by the agent. In CI, where the private file does not exist, run the family without `private_terms_required` to check the path shapes, and run the full check where the terms file lives.

## What It Does Not Check

Only text is judged. A private term in a file name or a folder name is not found, and neither is a term in a file the scan skips. The allow list works by file, not by rule, so an allowed file is exempt from every rule of the family.
