# Check GitHub Events

This guide checks the text people and agents type on GitHub itself: a pull request's title and body, the commit messages of a pull request or a push, and the bodies of comments and reviews. It uses `guardline github-event` through two reusable workflows, so a repository carries about ten lines of YAML and no script of its own. For the lines a pull request adds to files, see [scan in CI](scan-in-ci.md).

## Before You Start

The two workflows live in the Guardline repository and install Guardline from PyPI by release number. Use the first release whose [changelog](../../CHANGELOG.md) lists `guardline github-event`, and write three things in each caller below:

- `FULL_COMMIT_SHA_OF_THE_RELEASE`: the full commit id of that release's tag, so the workflow you call cannot change under you.
- `vX.Y.Z`: the tag, as a comment for the reader.
- `X.Y.Z`: the same release number, which the workflow installs.

## Check Pull Requests and Pushes

Add this as `.github/workflows/attribution-check.yml`:

```yaml
name: attribution-check
on:
  pull_request:
    types: [opened, edited, reopened, synchronize]
  push:
permissions: {}
jobs:
  check:
    permissions:
      contents: read
    uses: klappe-pm/guardline/.github/workflows/github-event.yml@FULL_COMMIT_SHA_OF_THE_RELEASE # vX.Y.Z
    with:
      guardline-version: "X.Y.Z"
```

The job checks out the full history, reads the commit messages with git and fails on any finding. The check appears as `check / github-event`; that is the name to require in a branch rule. The `edited` type makes a corrected title or body run the check again.

## Check Comments and Reviews

Add this as a second file, `.github/workflows/attribution-check-comment.yml`:

```yaml
name: attribution-check-comment
on:
  issue_comment:
    types: [created, edited]
  pull_request_review_comment:
    types: [created, edited]
  pull_request_review:
    types: [submitted, edited]
permissions: {}
jobs:
  check:
    permissions: {}
    uses: klappe-pm/guardline/.github/workflows/github-event-comment.yml@FULL_COMMIT_SHA_OF_THE_RELEASE # vX.Y.Z
    with:
      guardline-version: "X.Y.Z"
```

Keep the two files apart and never require this second check. A skipped job still reports its check, and a skipped check satisfies a required one, so a comment event must never run the workflow a merge waits for. A comment also cannot always be edited away, so an old comment must not block a merge. A finding here fails only this run and shows in the Actions list. Add `issues` with `types: [opened, edited]` to check issue titles and bodies the same way.

## Widen the Families

Both workflows run the attribution family. To also catch a pasted credential, pass `families`:

```text
    with:
      guardline-version: "X.Y.Z"
      families: attribution,token
```

Quoted attribution inside a closed fenced code block of a title, body or comment is skipped. A token inside a code block is still reported, and a commit message gets no exception.

## What the Workflows Do Not Read

Both workflows pass `--no-config`, so a pull request cannot switch its own check off by adding a configuration file. To use your own rule file or disable a rule, run the command in a job of your own with `--config` naming a file from the base branch; the options are in the [CLI reference](../reference/cli.md#guardline-github-event).

## Try It Locally

Save an event as a file and name it. The exit status is 0 for clean, 1 for a finding and 2 when the event cannot be judged:

```bash
guardline github-event --event-file /path/to/event.json --event-name pull_request --repo /path/to/checkout
```
