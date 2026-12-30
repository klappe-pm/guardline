# Change Settings on a Page

This guide changes a project's settings in a browser, with no file to edit. You need the `guardline` command; see [install](install.md).

## Open the Page

In the project's folder run:

```bash
guardline ui
```

The page opens in your browser. It runs on your computer only, and the address works once. To open the page again, run the command again.

## Change Something

1. Under Mode, choose whether a finding stops the action or is only listed.
2. Under Rule Families, turn on the groups of rules you want. At least one must be on.
3. Under Rules, turn off a single rule that gets in the way. Find A Rule searches names and descriptions.
4. Under Skipped Files, name files that should not be scanned, one pattern on each line.
5. Press Save Settings. Nothing changes before you do.

The page writes the same `guardline.toml` that the commands read, so commit it to share the settings. If someone changed the file meanwhile, the page says so and writes nothing; load it again.

## See What the Rules Do

Try It checks a text or a command that you paste. Check Project checks the project's files. Both use the saved settings, and both name the rule and the line, never the text that matched.

## Turn Guardline On

The page changes settings; it does not install anything. Under Set Up, copy the text for Claude Code or pre-commit into the file it names. The Claude Code hook reads only the file its command names, as [use with Claude Code](use-with-claude-code.md) explains.

## Stop It

Press Stop Guardline, or Control-C in the terminal. It also stops by itself after 30 minutes without use.
