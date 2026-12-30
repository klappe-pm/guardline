# Package Data

This page describes the data files that ship inside the package and how the code reads them. They are the rule files (the built-in families, which always load, and the optional families, which load only when a project switches them on) and the local page of `guardline ui`. They are read through `importlib.resources`, never through a path built from `__file__`, so they load from a wheel, a zip import or an editable install alike.

## Files

| file | family | rules |
| --- | --- | --- |
| `guardline/data/rules/attribution.toml` | attribution | 9 |
| `guardline/data/rules/env-dump.toml` | env-dump | 15 |
| `guardline/data/rules/token.toml` | token | 29 |

The optional families sit in a folder of their own, so the loader of the built-in rules never reads them.

| file | family | rules |
| --- | --- | --- |
| `guardline/data/optional/house.toml` | house | 5 |
| `guardline/data/optional/private-names.toml` | private-names | 4 |

The local page is four files that load nothing from anywhere else.

| file | what it is |
| --- | --- |
| `guardline/data/ui/index.html` | the page |
| `guardline/data/ui/app.js` | its behavior |
| `guardline/data/ui/app.css` | its layout, with no color values |
| `guardline/data/ui/tokens.css` | the color tokens, for light and dark |

The format of a rule file is described in the [rule file format](rule-file-format.md). The `private-names` file holds shapes only. No term ships in the package.

## How They Are Read

`builtin_rules()` in `guardline/rules.py` lists `guardline/data/rules` with `importlib.resources.files("guardline").joinpath("data", "rules")`, sorts the entries by file name, parses each `.toml` file and returns the rules as a tuple. The result is cached for the life of the process. A file that fails validation raises `RuleError` at first use, which is why `tests/test_rules.py` loads every file.

`optional_rules(family)` in `guardline/optional.py` reads one file of `guardline/data/optional` the same way, by the family's name, and caches it. `tests/test_optional_families.py` loads both files and runs every rule against its examples.

## How They Are Built into the Wheel

`pyproject.toml` lists `artifacts = ["guardline/data/**"]` for both the wheel and the sdist, so hatchling includes the non-Python files. A new data directory needs the same pattern to be covered. After changing it, build a wheel and list its contents to confirm the files are present.

## No Network, No Home

By default the package reads nothing else: no file under the home directory, no network, no environment variable. `guardline macbolt` reads and, with `--apply`, writes MacBolt's commands file in the home directory. `guardline ui` listens on 127.0.0.1 while it runs and contacts nothing. Configuration and extra rule files are read only from paths the caller names or from the directory walk described in [configuration](configuration.md). Two things are read only on request. When the `private-names` family is switched on, the `GUARDLINE_PRIVATE_TERMS_FILE` environment variable is read, and the private terms file it or the configuration names. When the hook judges a publishing command that names a message file, that file is read, as the [hook protocol](hook-protocol.md#message-files) describes.
