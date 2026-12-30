# Use with MacBolt

This guide puts Guardline's commands into MacBolt, a Mac app that lists your projects and runs saved commands in them. You need MacBolt, opened at least once, and the `guardline` command; see [install](install.md).

## See the Change

```bash
guardline macbolt
```

It prints what would be added and writes nothing.

## Add the Commands

```bash
guardline macbolt --apply
```

Open MacBolt again. Its Commands section now has a Guardline group. Choose a project, then Open The Settings Page to change its settings without editing a file, or one of the checks.

Your own commands are not touched, and the file as it was is saved beside it. Run the same command after you move or reinstall Guardline, because the group names the command's full path.

## Take Them Out

```bash
guardline macbolt --remove --apply
```

The [cli reference](../reference/cli.md#guardline-macbolt) says which files it refuses to change.
