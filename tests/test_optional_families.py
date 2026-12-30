"""The optional rule families: ``house`` and ``private-names``.

Both are off unless a configuration or a command line switches them on. Samples are
assembled from fragments, so this file holds no dash character, no trailer, no key and
no home folder path of its own.
"""

from __future__ import annotations

import io
import json
import os
from collections import Counter
from pathlib import Path

import pytest

from guardline import Scanner, builtin_rules
from guardline.cli import main
from guardline.config import (
    Config,
    build_ruleset,
    build_scanner,
    config_from_table,
    enabled_optional_families,
    private_term_rules,
)
from guardline.errors import ConfigError, RuleError
from guardline.hook import run_hook
from guardline.model import Rule
from guardline.optional import (
    MAX_TERM_CHARS,
    MAX_TERMS,
    OPTIONAL_FAMILIES,
    TERMS_FILE_VARIABLE,
    load_private_terms,
    optional_rules,
    refuse_terms_file_in_repository,
    terms_file,
)
from guardline.rules import verify_rule_examples
from tests.helpers import assert_absent, call_within
from tests.samples import CLEAN_COMMIT

EM_DASH = "\u2014"
EN_DASH = "\u2013"
ANY_TRAILER = "Co-Authored-" + "By: Dana Lee <dana@example.com>"
SUPABASE_KEY = "sb_" + "secret_" + "Zq9Xk2" * 5
TASK_LINK = "https://chatgpt" + ".com/codex/tasks/" + "task_" + "e_0123456789abcdef"
MAC_HOME = "/Us" + "ers/" + "someone/projects/app"
LINUX_HOME = "/ho" + "me/" + "someone/projects/app"
WINDOWS_HOME = "C:\\Us" + "ers\\" + "someone\\projects"
FILE_ADDRESS = "file://" + MAC_HOME
PRIVATE_TERM = "zq" + "xv-private"
PATTERN_TERM = "WI" + "-9[0-9]{3}"
PATTERN_SAMPLE = "WI" + "-9123"

ALL_OPTIONAL = [rule for family in OPTIONAL_FAMILIES for rule in optional_rules(family)]


@pytest.fixture(autouse=True)
def clean_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Run from an empty repository, with no terms file named by the environment."""
    monkeypatch.delenv(TERMS_FILE_VARIABLE, raising=False)
    project = tmp_path / "project"
    project.mkdir()
    (project / ".git").mkdir()
    monkeypatch.chdir(project)
    return project


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    """A folder outside the repository, where a private terms file belongs."""
    folder = tmp_path / "outside"
    folder.mkdir()
    return folder


@pytest.fixture
def run(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    def invoke(*argv: str, stdin: str = "") -> tuple[int, str, str]:
        monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
        code = main(list(argv))
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return invoke


def scanner_for(*families: str, config: Config | None = None, **options: object) -> Scanner:
    return build_scanner(config or Config(), optional_families=families, **options)  # type: ignore[arg-type]


def ids(scanner: Scanner, text: str, source: str = "<text>") -> set[str]:
    return {finding.rule_id for finding in scanner.scan_text(text, source)}


def write_terms(folder: Path, *lines: str) -> Path:
    path = folder / "terms.txt"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# the packaged data -----------------------------------------------------------------


def test_the_optional_families_are_off_by_default() -> None:
    families = {rule.family for rule in builtin_rules()}
    assert families == {"attribution", "env-dump", "token"}
    assert {rule.family for rule in Scanner().rules} == families
    assert {rule.family for rule in build_ruleset(Config())} == families
    text = f"one {EM_DASH} two\n{ANY_TRAILER}\n{MAC_HOME}\n{TASK_LINK}\n"
    assert Scanner().scan_text(text) == []


def test_each_optional_file_holds_only_its_own_family() -> None:
    counts = Counter(rule.family for rule in ALL_OPTIONAL)
    assert counts == {"house": 5, "private-names": 4}
    for family in OPTIONAL_FAMILIES:
        assert {rule.family for rule in optional_rules(family)} == {family}
        assert all(rule.id.startswith(family + "-") for rule in optional_rules(family))


def test_no_optional_id_is_taken_by_a_builtin_rule() -> None:
    taken = {rule.id for rule in builtin_rules()}
    assert not taken & {rule.id for rule in ALL_OPTIONAL}


@pytest.mark.parametrize("rule", ALL_OPTIONAL, ids=[rule.id for rule in ALL_OPTIONAL])
def test_each_optional_rule_passes_its_own_examples(rule: Rule) -> None:
    ruleset = (*builtin_rules(), *ALL_OPTIONAL)
    assert verify_rule_examples(rule, ruleset) == []
    assert rule.example_fires != rule.example_clean
    assert rule.description.endswith(".")


def test_an_unknown_optional_family_is_an_error() -> None:
    with pytest.raises(ConfigError, match="unknown optional family: nope"):
        optional_rules("nope")
    with pytest.raises(ConfigError, match="unknown optional family"):
        config_from_table({"optional_families": ["attribution"]}, Path("guardline.toml"))
    with pytest.raises(ConfigError, match="unknown optional family"):
        build_ruleset(Config(), optional_families=["hous"])


# the house family ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "rule_id"),
    [
        (f"the plan {EM_DASH} approved", "house-em-dash"),
        (f"pages 3{EN_DASH}5", "house-en-dash"),
        (f"fix: parser\n\n{ANY_TRAILER}\n", "house-co-author-trailer"),
        (f"  {ANY_TRAILER.lower()}", "house-co-author-trailer"),
        (f'createClient(url, "{SUPABASE_KEY}")', "house-supabase-secret-key"),
        (f"see {TASK_LINK}", "house-codex-task-link"),
    ],
)
def test_the_house_family_fires(text: str, rule_id: str) -> None:
    assert rule_id in ids(scanner_for("house"), text)


@pytest.mark.parametrize(
    "text",
    [
        "git checkout main -- file.txt",
        "npm run test -- --watch",
        "| a | b |\n| --- | --- |\n| 1 - 2 | x |\n",
        "---\ntitle: A Page - With A Subtitle\nitems:\n  - one\n  - two\n---\n",
        "total = first - second  # a - b\n",
        "- a list item\n  - a nested item\n",
        "The trailer Co-Authored-By is named mid sentence: fine.",
        "const sb_secret_rotation_interval_seconds = 3600",
    ],
)
def test_the_house_family_stays_quiet_on_hyphens_flags_tables_and_yaml(text: str) -> None:
    """A hyphen is never a finding: only the two dash characters are."""
    assert not {rule for rule in ids(scanner_for("house"), text) if rule.startswith("house-")}


def test_the_house_family_judges_commit_text_and_added_lines(run, clean_environment: Path) -> None:  # type: ignore[no-untyped-def]
    message = clean_environment / "message.txt"
    message.write_text(f"fix: parser {EM_DASH} again\n", encoding="utf-8")
    assert run("scan", "--no-stdin", str(message))[0] == 0
    code, out, _ = run("scan", "--optional-family", "house", "--no-stdin", str(message))
    assert (code, "house-em-dash" in out) == (1, True)
    assert_absent(EM_DASH, out)


def test_one_configuration_line_switches_the_house_family_on(run, clean_environment: Path) -> None:  # type: ignore[no-untyped-def]
    (clean_environment / "guardline.toml").write_text(
        'optional_families = ["house"]\n', encoding="utf-8"
    )
    text = clean_environment / "notes.md"
    text.write_text(f"pages 3{EN_DASH}5\n", encoding="utf-8")
    code, out, _ = run("scan", str(text))
    assert (code, "house-en-dash" in out) == (1, True)
    code, out, _ = run("config", "show", "--format", "json")
    assert "house" in json.loads(out)["families"]
    code, out, _ = run("rules", "list")
    assert "house-co-author-trailer\thouse\ttext" in out


def test_a_narrowed_configuration_keeps_the_optional_family_it_switches_on() -> None:
    config = Config(families=("token",), optional_families=("house",))
    assert {rule.family for rule in build_scanner(config).rules} == {"token", "house"}
    narrowed = build_scanner(config, families=["token"])
    assert {rule.family for rule in narrowed.rules} == {"token"}
    assert enabled_optional_families(config, ["house", "private-names"]) == (
        "house",
        "private-names",
    )


def test_a_project_rule_file_keeps_working_beside_the_house_family(
    run,  # type: ignore[no-untyped-def]
    clean_environment: Path,
) -> None:
    own = clean_environment / "own.toml"
    own.write_text(
        'schema_version = 1\n\n[[rule]]\nid = "team-todo"\nfamily = "team"\n'
        'description = "A marker left in text."\npattern = "TODO-TEAM"\n'
        'example_fires = "TODO-TEAM later"\nexample_clean = "done"\n',
        encoding="utf-8",
    )
    text = clean_environment / "notes.md"
    text.write_text(f"TODO-TEAM {EM_DASH} later\n", encoding="utf-8")
    code, out, _ = run("scan", "--optional-family", "house", "--rules", str(own), str(text))
    assert code == 1
    assert "team-todo" in out
    assert "house-em-dash" in out


def test_a_copied_house_file_and_the_family_together_are_an_error(
    run,  # type: ignore[no-untyped-def]
    clean_environment: Path,
) -> None:
    """The copied file uses the same ids, so keeping both is loud, not silent."""
    copied = clean_environment / "house-rules.toml"
    copied.write_text(
        'schema_version = 1\n\n[[rule]]\nid = "house-em-dash"\nfamily = "house"\n'
        'description = "A dash."\npattern = "\\u2014"\n'
        'example_fires = "a \\u2014 b"\nexample_clean = "a, b"\n',
        encoding="utf-8",
    )
    code, _, err = run("scan", "--optional-family", "house", "--rules", str(copied), "--no-stdin")
    assert code == 2
    assert "house-em-dash: id is already used by another rule" in err
    with pytest.raises(RuleError):
        build_ruleset(Config(), [copied], optional_families=["house"])
    assert run("scan", "--rules", str(copied), "--no-stdin")[0] == 0


def test_rules_check_verifies_an_optional_family_when_asked(run) -> None:  # type: ignore[no-untyped-def]
    builtin = len(builtin_rules())
    assert run("rules", "check") == (0, f"ok: {builtin} rule(s) validated\n", "")
    code, out, _ = run("rules", "--optional-family", "house", "check")
    assert (code, out) == (0, f"ok: {builtin + 5} rule(s) validated\n")
    code, out, _ = run(
        "rules", "--optional-family", "house", "--optional-family", "private-names", "check"
    )
    assert (code, out) == (0, f"ok: {builtin + 9} rule(s) validated\n")
    assert run("rules", "--optional-family", "nope", "check")[0] == 2


def test_the_hook_denies_house_text_when_the_family_is_on(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = json.dumps(
        {"tool_name": "Bash", "tool_input": {"command": f"git commit -m 'a {EM_DASH} b'"}}
    )
    monkeypatch.setattr("sys.stdin", io.StringIO(payload))
    assert main(["hook"]) == 0
    assert capsys.readouterr().out == ""
    monkeypatch.setattr("sys.stdin", io.StringIO(payload))
    assert main(["hook", "--optional-family", "house"]) == 0
    out = capsys.readouterr().out
    assert "house-em-dash" in out
    assert_absent(EM_DASH, out)


# the private-names family: shapes --------------------------------------------------


@pytest.mark.parametrize(
    ("text", "rule_id"),
    [
        (f"open {MAC_HOME}", "private-names-home-path-macos"),
        (f'path = "{MAC_HOME}"', "private-names-home-path-macos"),
        (f"PATH=/usr/bin:{MAC_HOME}/bin", "private-names-home-path-macos"),
        (f"cd {LINUX_HOME}", "private-names-home-path-linux"),
        (f"copy {WINDOWS_HOME}", "private-names-home-path-windows"),
        (f"copy {WINDOWS_HOME.replace(chr(92), '/')}", "private-names-home-path-windows"),
        (f"copy {WINDOWS_HOME.replace(chr(92), chr(92) * 2)}", "private-names-home-path-windows"),
        (f"see {FILE_ADDRESS}", "private-names-file-address"),
        (f"see file://localhost{LINUX_HOME}", "private-names-file-address"),
        ("see file:///C:/Us" + "ers/someone/x.md", "private-names-file-address"),
    ],
)
def test_the_private_names_shapes_fire(text: str, rule_id: str) -> None:
    assert rule_id in ids(scanner_for("private-names"), text)


@pytest.mark.parametrize(
    "text",
    [
        "open src/Us" + "ers/list.tsx",
        "import page from './app/ho" + "me/page'",
        "https://example.com/api/Us" + "ers/42",
        "cd ~/projects/app",
        'cd "$HOME/projects/app"',
        "the /Us" + "ers/<name>/ folder holds one folder per person",
        "see file:///usr/share/doc/notes.md",
        "drive C: holds a Us" + "ers folder",
        "https://example.org/ho" + "me/en",
        "src_/Us" + "ers/x and 100%/ho" + "me/x",
    ],
)
def test_the_private_names_shapes_stay_quiet_on_look_alikes(text: str) -> None:
    assert ids(scanner_for("private-names"), text) == set()


def test_the_shapes_find_nothing_in_this_repository() -> None:
    """The package's own tree is clean under the shapes it ships."""
    from tests.conftest import ROOT
    from tests.test_no_personal_terms import tracked_files

    scanner = scanner_for("private-names", families=["private-names"])
    hits = []
    for path in tracked_files():
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        hits += [
            f"{path.relative_to(ROOT)}:{finding.line}: {finding.rule_id}"
            for finding in scanner.scan_text(text)
        ]
    assert not hits, "\n".join(hits[:50])


def test_the_family_ships_no_terms() -> None:
    """With no terms file, only the four shapes run, and no name of any kind is known."""
    scanner = scanner_for("private-names")
    private = [rule for rule in scanner.rules if rule.family == "private-names"]
    assert sorted(rule.id for rule in private) == [
        "private-names-file-address",
        "private-names-home-path-linux",
        "private-names-home-path-macos",
        "private-names-home-path-windows",
    ]
    assert private_term_rules(Config(), {}) == ()


# the private-names family: terms ---------------------------------------------------


def test_terms_are_read_at_run_time_from_a_file_outside_the_repository(outside: Path) -> None:
    terms = write_terms(outside, "# a comment", "", PRIVATE_TERM, f"re:{PATTERN_TERM}")
    scanner = scanner_for("private-names", environ={TERMS_FILE_VARIABLE: str(terms)})
    assert ids(scanner, f"about {PRIVATE_TERM.upper()} today") == {"private-names-term-3"}
    assert ids(scanner, f"see {PATTERN_SAMPLE}") == {"private-names-term-4"}
    assert ids(scanner, "nothing private here") == set()


def test_the_configuration_names_the_terms_file_and_the_environment_wins(
    outside: Path, clean_environment: Path
) -> None:
    from_config = write_terms(outside, PRIVATE_TERM)
    other = outside / "other.txt"
    other.write_text("another-" + "term\n", encoding="utf-8")
    origin = clean_environment / "guardline.toml"
    config = config_from_table(
        {"optional_families": ["private-names"], "private_terms_file": str(from_config)}, origin
    )
    assert config.private_terms_file == from_config
    assert ids(build_scanner(config, environ={}), PRIVATE_TERM) == {"private-names-term-1"}
    won = build_scanner(config, environ={TERMS_FILE_VARIABLE: str(other)})
    assert ids(won, PRIVATE_TERM) == set()
    assert terms_file(from_config, {TERMS_FILE_VARIABLE: "  "}) == from_config
    assert terms_file(None, {}) is None
    relative = config_from_table({"private_terms_file": "../outside/terms.txt"}, origin)
    assert relative.private_terms_file == origin.parent / "../outside/terms.txt"
    assert ids(
        build_scanner(relative, optional_families=["private-names"], environ={}), PRIVATE_TERM
    ) == {"private-names-term-1"}


def test_the_process_environment_names_the_terms_file(
    outside: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    terms = write_terms(outside, PRIVATE_TERM)
    monkeypatch.setenv(TERMS_FILE_VARIABLE, str(terms))
    assert terms_file(None) == terms
    assert ids(scanner_for("private-names"), PRIVATE_TERM) == {"private-names-term-1"}


def test_a_required_terms_file_that_is_missing_is_a_failure(
    run,  # type: ignore[no-untyped-def]
    outside: Path,
    clean_environment: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (clean_environment / "guardline.toml").write_text(
        'optional_families = ["private-names"]\nprivate_terms_required = true\n',
        encoding="utf-8",
    )
    clean = clean_environment / "clean.txt"
    clean.write_text(CLEAN_COMMIT, encoding="utf-8")
    code, out, err = run("scan", str(clean))
    assert (code, out) == (2, "")
    assert "requires a private terms file and none is named" in err
    monkeypatch.setenv(TERMS_FILE_VARIABLE, str(outside / "absent.txt"))
    code, _, err = run("scan", str(clean))
    assert code == 2
    assert "cannot read the private terms file: FileNotFoundError" in err
    monkeypatch.setenv(TERMS_FILE_VARIABLE, str(write_terms(outside, PRIVATE_TERM)))
    assert run("scan", str(clean)) == (0, "", "")


def test_a_named_terms_file_that_is_missing_fails_even_when_not_required(outside: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read the private terms file"):
        scanner_for("private-names", environ={TERMS_FILE_VARIABLE: str(outside / "absent.txt")})


def test_the_hook_denies_when_the_required_terms_file_is_missing(
    outside: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = outside / "guardline.toml"
    config.write_text(
        'optional_families = ["private-names"]\nprivate_terms_required = true\n',
        encoding="utf-8",
    )
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}})
    monkeypatch.setattr("sys.stdin", io.StringIO(payload))
    assert main(["hook", "--config", str(config)]) == 0
    out = capsys.readouterr().out
    assert '"permissionDecision": "deny"' in out
    assert "ConfigError" in out


def test_private_names_keys_are_validated() -> None:
    origin = Path("guardline.toml")
    with pytest.raises(ConfigError, match="private_terms_required must be true or false"):
        config_from_table({"private_terms_required": "yes"}, origin)
    for bad in ("", "  ", 3):
        with pytest.raises(ConfigError, match="private_terms_file must be a non-empty string"):
            config_from_table({"private_terms_file": bad}, origin)
    with pytest.raises(ConfigError, match="private_names_allow must be a list"):
        config_from_table({"private_names_allow": "LICENSE"}, origin)


def test_a_terms_file_inside_the_repository_is_refused(
    clean_environment: Path, outside: Path
) -> None:
    inside = write_terms(clean_environment, PRIVATE_TERM)
    with pytest.raises(ConfigError, match="inside the repository"):
        scanner_for("private-names", environ={TERMS_FILE_VARIABLE: str(inside)})
    deeper = clean_environment / "a" / "b"
    deeper.mkdir(parents=True)
    with pytest.raises(ConfigError, match="inside the repository"):
        refuse_terms_file_in_repository(inside, (deeper,))
    # The configuration file's own repository counts too, wherever the command runs.
    other = outside / "repo"
    (other / ".git").mkdir(parents=True)
    config = Config(
        optional_families=("private-names",),
        private_terms_file=write_terms(other, PRIVATE_TERM),
        origin=other / "guardline.toml",
    )
    with pytest.raises(ConfigError, match="inside the repository"):
        build_scanner(config, environ={})
    refuse_terms_file_in_repository(write_terms(outside, PRIVATE_TERM), (clean_environment,))
    refuse_terms_file_in_repository(inside, (Path(os.path.abspath(os.sep)),))


@pytest.mark.parametrize(
    ("lines", "fragment"),
    [
        ((), "holds no terms"),
        (("# only a comment", ""), "holds no terms"),
        (("re:(a+)+$",), "line 1: not a usable term"),
        (("ok", "re:[unclosed"), "line 2: not a usable term"),
        (("re:x*",), "line 1: not a usable term"),
        (("y" * (MAX_TERM_CHARS + 1),), "line 1: not a usable term"),
        (tuple(f"term-{n}" for n in range(MAX_TERMS + 1)), f"more than {MAX_TERMS} terms"),
    ],
)
def test_a_terms_file_that_cannot_be_used_is_a_configuration_error(
    outside: Path, lines: tuple[str, ...], fragment: str
) -> None:
    terms = write_terms(outside, *lines)
    with pytest.raises(ConfigError, match=fragment) as raised:
        load_private_terms(terms)
    for line in lines:
        if line and not line.startswith("#") and len(line) > 3:
            assert_absent(line, str(raised.value))


def test_a_terms_file_that_is_not_a_small_utf8_file_is_refused(outside: Path) -> None:
    binary = outside / "binary.txt"
    binary.write_bytes(b"\xff\xfe\x00term")
    with pytest.raises(ConfigError, match="UnicodeDecodeError"):
        load_private_terms(binary)
    with pytest.raises(ConfigError, match=r"IsADirectoryError|not a regular file"):
        load_private_terms(outside)
    large = outside / "large.txt"
    large.write_bytes(b"a\n" * (600 * 1024))
    with pytest.raises(ConfigError, match="larger than"):
        load_private_terms(large)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs a FIFO")
def test_a_fifo_terms_file_is_refused_without_blocking(outside: Path) -> None:
    fifo = outside / "terms.fifo"
    os.mkfifo(fifo)

    def load() -> str:
        with pytest.raises(ConfigError) as raised:
            load_private_terms(fifo)
        return str(raised.value)

    assert "not a regular file" in call_within(5, load)


def test_a_term_never_reaches_any_output(
    run,  # type: ignore[no-untyped-def]
    outside: Path,
    clean_environment: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    terms = write_terms(outside, PRIVATE_TERM, f"re:{PATTERN_TERM}")
    monkeypatch.setenv(TERMS_FILE_VARIABLE, str(terms))
    dirty = clean_environment / "notes.md"
    dirty.write_text(f"line one\nabout {PRIVATE_TERM} and {PATTERN_SAMPLE}\n", encoding="utf-8")
    family = ("--optional-family", "private-names")
    outputs: list[str] = []
    for fmt in ("text", "json"):
        code, out, err = run("scan", *family, "--format", fmt, str(dirty))
        assert code == 1
        assert "private-names-term-1" in out
        assert "private-names-term-2" in out
        outputs += [out, err]
    assert f"{dirty}:2:7: private-names-term-1 [private-names]" in outputs[0]
    for fmt in ("text", "json"):
        code, out, err = run("rules", *family, "list", "--format", fmt)
        assert "private-names-term-2" in out
        outputs += [out, err]
    payload = json.dumps({"tool_name": "Write", "tool_input": {"content": dirty.read_text()}})
    for deny_with in ("json", "exit-code"):
        code, out, err = run("hook", *family, "--deny-with", deny_with, stdin=payload)
        assert "private-names-term-1" in out + err
        outputs += [out, err]
    scanner = scanner_for("private-names")
    result = run_hook(payload, scanner, mode="report")
    outputs += [result.stdout, result.stderr]
    outputs += [str(finding.to_dict()) for finding in scanner.scan_text(dirty.read_text())]
    for value in (PRIVATE_TERM, PATTERN_TERM, PATTERN_SAMPLE):
        assert_absent(value, *outputs)


# the private-names family: the allow list ------------------------------------------


def test_the_allow_list_exempts_files_by_path(outside: Path) -> None:
    terms = write_terms(outside, PRIVATE_TERM)
    config = Config(
        optional_families=("private-names", "house"),
        private_names_allow=("LICENSE", "docs/legal/*.md"),
    )
    scanner = build_scanner(config, environ={TERMS_FILE_VARIABLE: str(terms)})
    text = f"by {PRIVATE_TERM} {EM_DASH} at {MAC_HOME}\n"
    everything = {"private-names-term-1", "private-names-home-path-macos", "house-em-dash"}
    assert ids(scanner, text, "README.md") == everything
    for allowed in ("LICENSE", "pkg/LICENSE", "docs/legal/notice.md", "/abs/repo/docs/legal/n.md"):
        assert ids(scanner, text, allowed) == {"house-em-dash"}, allowed
    assert ids(scanner, text, "docs/other/notice.md") == everything


def test_the_allow_list_applies_to_the_file_an_edit_writes(outside: Path) -> None:
    terms = write_terms(outside, PRIVATE_TERM)
    config = Config(optional_families=("private-names",), private_names_allow=("LICENSE",))
    scanner = build_scanner(config, environ={TERMS_FILE_VARIABLE: str(terms)})

    def judged(tool: str, **tool_input: str) -> set[str]:
        payload = {"tool_name": tool, "tool_input": tool_input}
        return {finding.rule_id for finding in scanner.scan_payload(payload)}

    assert judged("Write", file_path="/repo/LICENSE", content=PRIVATE_TERM) == set()
    assert judged("Write", file_path="/repo/README.md", content=PRIVATE_TERM) == {
        "private-names-term-1"
    }
    assert judged("NotebookEdit", notebook_path="/repo/LICENSE", new_source=PRIVATE_TERM) == set()
    # A tool that is not an edit names no file, so nothing is exempt.
    assert judged("Other", file_path="/repo/LICENSE", content=PRIVATE_TERM) == {
        "private-names-term-1"
    }
    assert judged("Write", content=PRIVATE_TERM) == {"private-names-term-1"}


def test_the_allow_list_is_read_from_the_configuration(run, clean_environment: Path) -> None:  # type: ignore[no-untyped-def]
    (clean_environment / "guardline.toml").write_text(
        'optional_families = ["private-names"]\nprivate_names_allow = ["fixtures/*"]\n',
        encoding="utf-8",
    )
    (clean_environment / "fixtures").mkdir()
    for name in ("fixtures/sample.txt", "notes.txt"):
        (clean_environment / name).write_text(f"open {MAC_HOME}\n", encoding="utf-8")
    assert run("scan", "fixtures/sample.txt") == (0, "", "")
    code, out, _ = run("scan", "notes.txt")
    assert (code, "private-names-home-path-macos" in out) == (1, True)


def test_the_hook_protects_the_terms_file_from_edits(
    outside: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    terms = write_terms(outside, PRIVATE_TERM)
    monkeypatch.setenv(TERMS_FILE_VARIABLE, str(terms))
    payload = json.dumps(
        {"tool_name": "Write", "tool_input": {"file_path": str(terms), "content": "x"}}
    )
    monkeypatch.setattr("sys.stdin", io.StringIO(payload))
    assert main(["hook", "--optional-family", "private-names"]) == 0
    assert "guardline-config-edit" in capsys.readouterr().out


# the documents ---------------------------------------------------------------------


@pytest.mark.repo_only
def test_the_rules_reference_lists_every_optional_rule_once() -> None:
    from tests.conftest import ROOT

    text = (ROOT / "docs/reference/rules.md").read_text(encoding="utf-8")
    for rule in ALL_OPTIONAL:
        assert text.count(f"| `{rule.id}` |") == 1, rule.id
        assert rule.description in text, rule.id
    package_data = (ROOT / "docs/reference/package-data.md").read_text(encoding="utf-8")
    for family, count in Counter(rule.family for rule in ALL_OPTIONAL).items():
        assert f"| `guardline/data/optional/{family}.toml` | {family} | {count} |" in package_data
    configuration = (ROOT / "docs/reference/configuration.md").read_text(encoding="utf-8")
    for key in (
        "optional_families",
        "private_terms_file",
        "private_terms_required",
        "private_names_allow",
    ):
        assert f"| `{key}` |" in configuration, key
    assert TERMS_FILE_VARIABLE in configuration
    cli = (ROOT / "docs/reference/cli.md").read_text(encoding="utf-8")
    assert "| `--optional-family NAME` |" in cli


def test_the_optional_files_are_package_data() -> None:
    from importlib import resources

    names = sorted(
        item.name for item in resources.files("guardline").joinpath("data", "optional").iterdir()
    )
    assert names == ["house.toml", "private-names.toml"]
