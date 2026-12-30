# Hook Protocol

This page describes what `guardline hook` reads, which parts of a tool call it judges, and exactly what it writes. The payload format is the Claude Code `PreToolUse` JSON object.

## Input

One JSON object on standard input. Empty input is not allowed: in block mode it is a deny, because a hook that is handed nothing has not judged anything. A payload that is valid JSON but not an object (an array, a string, a number or `null`) is a deny for the same reason. Invalid UTF-8 bytes are replaced and the payload is still judged. The command reads at most four times `max_text_chars` bytes plus one from standard input (4 MiB by default), and a payload longer than that is a deny before it is parsed, saying it is longer than the limit. Inside a payload, every dictionary key is judged for tokens as text, and all string values and keys of `tool_input` together may hold `max_text_chars` characters, and all command values together `max_command_chars`; over either, the whole tool input is refused with a `guardline-input-too-large` finding instead of being scanned value by value.

| field | meaning |
| --- | --- |
| `hook_event_name` | copied into the decision as `hookEventName`; default `PreToolUse` |
| `tool_name` | only `TodoWrite` is special: it is local bookkeeping and is never judged |
| `cwd` | the folder the tool call runs in. A relative message file path is read from here. When it is missing or not a string, the hook's own current folder is used |
| `tool_input` | a mapping (or a list); everything judged comes from here. When the payload names a `tool_name`, a missing `tool_input` or one that is a bare string, number or boolean is a deny in block mode, because the call would otherwise pass unjudged. A payload that names no tool has nothing to judge |

## What Is Judged

From `tool_input`:

- `command` or `cmd`, a string or a list of words (a list is joined as shell words). The shell command rules judge each simple command, text rules of every family except attribution judge the whole command text (so a secret passed as an argument is found), and attribution rules judge the text a publishing command carries: a `git commit`, `tag`, `notes`, `merge`, `commit-tree`, `revert` or `cherry-pick`, a `gh pr`, `issue`, `release` or `gist` verb that writes, a `gh api` call with a body or a non-GET method, and `glab mr`, `issue` or `release`, plus data heredoc bodies when such a command is present.
- the authored text fields `content`, `new_string`, `new_source`, `body`, `commit_message`, `message`, `title`, `description` and `text`, judged by the text rules of every family.
- each `edits` entry's `new_string`.

Findings are labelled with their field, for example `tool_input.content` or `tool_input.edits[1].new_string`.

## Message Files

A publishing command can name a file that holds the text it publishes. The hook reads that file and judges its text with every active family, so a credit line or a credential in the file is a finding like one typed into the command. The finding's source is the file's path and its line and column are positions in the file.

| command | arguments read as a message file |
| --- | --- |
| `git commit`, `tag`, `notes`, `merge`, `commit-tree` | `-F FILE`, `-FFILE`, a short option group that ends in `F` such as `-aF FILE`, `--file FILE`, `--file=FILE` |
| `gh pr`, `issue`, `release` verbs that write | `--body-file FILE`, `--body-file=FILE`, `--notes-file FILE`, `--notes-file=FILE`, `-F FILE`, `-FFILE` |
| `gh api` | `--input FILE` (a JSON request body: its text is judged, and so is each string in it, decoded), and `-F KEY=@FILE` or `--field KEY=@FILE` (attribution rules apply when the key is a message key such as `body`) |

A relative path is read from the payload's `cwd`. A `cd` or `pushd` earlier in the same command, and each `-C` of `git`, moves the folder; because a subshell can end that move, the file is then looked for in the moved folder and in `cwd`, and every copy found is judged.

The hook reads a message file only when it is a regular file of at most 1 MiB, opened without blocking. A file it cannot read safely is not skipped: the call is denied with a `guardline-body-file-unread` finding that names the path and the reason, never the content. That covers a file that does not exist, a folder, a FIFO or a device, a path under `/dev` or `/proc`, a symbolic link as the last part of the path (links in the folders above it are followed, as the system follows them), a file over the limit, a path or a folder written with a variable, a substitution or a wildcard, a file the same command also writes (by a redirect or with a program such as `tee` or `cp`), and more than 8 message files in one command. The deny reason then tells the author to write the file in an earlier call and name it by a plain path, or to pass the text in the command.

Standard input (`-F -`, `--body-file -`, `--input -`, `KEY=@-`) cannot be read by the hook. It is allowed when the command line itself shows the text, in a here-string, a heredoc or a piped `echo` or `printf`, because that text is already judged. Standard input fed any other way, such as `cat FILE | git commit -F -` or a `<` redirect, is denied with the same finding.

## Output

In block mode with a finding, the default `--deny-with json` writes this to standard output and exits 0:

```json
{
  "hookSpecificOutput": {
    "hookEventName": "PreToolUse",
    "permissionDecision": "deny",
    "permissionDecisionReason": "guardline blocked this tool call with 1 finding(s): token-github-token at tool_input.command line 1 column 14. Remove the flagged content and retry."
  }
}
```

The reason is also written to standard error. With `--deny-with exit-code`, standard output stays empty, the reason goes to standard error and the exit code is 2. The reason lists at most ten findings by rule id and position and counts the rest. It never contains matched text. A finding that stands for a limit, such as `guardline-input-too-large`, also names the limit in parentheses, for example `(The input is longer than 65536 characters and was not scanned)`. When an attribution rule fired, it also names `--allow-fenced-attribution`.

With no finding the hook writes nothing and exits 0. In report mode it writes the findings to standard error, one per line, and exits 0.

## Exit Codes

| code | meaning |
| --- | --- |
| 0 | allowed, or denied through the JSON decision, or report mode |
| 2 | denied, with `--deny-with exit-code` |

The hook never exits 1. Claude Code treats exit 1 as a non-blocking error and runs the tool anyway.

## Failure Handling

| situation | block mode | report mode |
| --- | --- | --- |
| empty input, or only whitespace within the size limit | deny | print and allow |
| input is not valid JSON | deny | print and allow |
| input nested too deeply for the JSON parser | deny, saying the payload nests too deeply to parse | print and allow |
| the JSON parser fails in any other way | deny, naming the exception class only | print and allow |
| a scanner exception | deny, naming the exception class only | print and allow |
| a configuration or rule file error | deny, with the error message | print and allow |
| input over the size limit | deny with a `guardline-input-too-large` finding | print and allow |
| payload longer than four times `max_text_chars`, checked before the empty check so a payload of whitespace is named as too long | deny before parsing, naming the limit | print and allow |
| a command too complex to split | deny with a `guardline-command-too-complex` finding | print and allow |
| a message file that cannot be read safely | deny with a `guardline-body-file-unread` finding that names the path | print and allow |
| the `private-names` family is on, requires a private terms file, and none can be read | deny, as a configuration error | print and allow |

The deny messages never contain matched text or exception messages, which could carry the input.
