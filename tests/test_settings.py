"""Changing settings from the command line, and the hook that keeps an agent from doing it."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

from guardline import Scanner
from guardline.cli import main
from guardline.hook import run_hook

RULE = "attribution-robot-byline"


@pytest.fixture(autouse=True)
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / ".git").mkdir()
    monkeypatch.chdir(tmp_path)
    return tmp_path


def table(project: Path) -> dict[str, object]:
    return tomllib.loads((project / "guardline.toml").read_text(encoding="utf-8"))


def test_set_creates_the_file_at_the_top_of_the_repository(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / "deep").mkdir()
    monkeypatch.chdir(project / "deep")
    assert main(["config", "set", "mode", "report"]) == 0
    assert table(project) == {"mode": "report"}


def test_a_change_keeps_comments_order_and_other_keys(project: Path) -> None:
    file = project / "guardline.toml"
    file.write_text(
        '# why\nmode = "block"  # note\nexclude = [\n  "a",  # one\n  "]",\n]\n\n'
        'families = ["token"]\n',
        encoding="utf-8",
    )
    assert main(["config", "add", "exclude", "b"]) == 0
    assert file.read_text(encoding="utf-8") == (
        '# why\nmode = "block"  # note\nexclude = ["a", "]", "b"]\n\nfamilies = ["token"]\n'
    )
    assert main(["config", "remove", "exclude", "a", "]"]) == 0
    assert table(project)["exclude"] == ["b"]
    assert main(["config", "unset", "exclude"]) == 0
    assert file.read_text(encoding="utf-8").startswith('# why\nmode = "block"  # note\n')
    assert "exclude" not in table(project)


def test_pyproject_changes_stay_inside_the_guardline_table(project: Path) -> None:
    file = project / "pyproject.toml"
    file.write_text(
        '[tool.guardline]\nmode = "block"\n\n[tool.other]\nmode = "x"\n', encoding="utf-8"
    )
    assert main(["config", "set", "mode", "report"]) == 0
    assert main(["config", "set", "exclude", "a"]) == 0
    assert tomllib.loads(file.read_text(encoding="utf-8"))["tool"] == {
        "guardline": {"mode": "report", "exclude": ["a"]},
        "other": {"mode": "x"},
    }


def test_rules_off_and_on(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["rules", "off", RULE]) == 0
    assert table(project) == {"disable": [RULE]}
    capsys.readouterr()
    assert main(["rules", "explain", RULE]) == 0
    assert f"state: off (turn it on: guardline rules on {RULE})" in capsys.readouterr().out
    assert main(["rules", "on", RULE]) == 0
    assert table(project) == {}


def test_explain_says_when_the_family_is_off(capsys: pytest.CaptureFixture[str]) -> None:
    from guardline.optional import optional_rules

    rule = optional_rules("house")[0].id
    assert main(["rules", "explain", rule]) == 0
    assert "state: off (the house family is off)" in capsys.readouterr().out


def test_dry_run_writes_nothing(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["config", "set", "mode", "report", "--dry-run"]) == 0
    assert '+mode = "report"' in capsys.readouterr().out
    assert not (project / "guardline.toml").exists()


@pytest.mark.parametrize(
    "argv",
    [
        ["config", "set", "mode", "loud"],
        ["config", "set", "mode", "block", "report"],
        ["config", "set", "families", "tokn"],
        ["config", "set", "max_text_chars", "many"],
        ["config", "set", "private_terms_required", "yes"],
        ["config", "remove", "exclude", "nothing"],
        ["config", "--no-config", "set", "mode", "report"],
        ["rules", "off", "no-such-rule"],
        ["rules", "explain", "no-such-rule"],
    ],
)
def test_a_bad_change_exits_2_and_writes_nothing(argv: list[str], project: Path) -> None:
    assert main(argv) == 2
    assert not (project / "guardline.toml").exists()


def test_removing_the_last_family_is_refused(project: Path) -> None:
    assert main(["config", "set", "families", "token"]) == 0
    assert main(["config", "remove", "families", "token"]) == 2
    assert table(project) == {"families": ["token"]}


def test_a_symbolic_link_is_refused(project: Path) -> None:
    (project / "real.toml").write_text("", encoding="utf-8")
    (project / "guardline.toml").symlink_to(project / "real.toml")
    assert main(["config", "set", "mode", "report"]) == 2
    assert (project / "real.toml").read_text(encoding="utf-8") == ""


def test_a_table_that_cannot_be_edited_safely_is_refused(project: Path) -> None:
    file = project / "pyproject.toml"
    text = '[tool]\nguardline = { mode = "block" }\n'
    file.write_text(text, encoding="utf-8")
    assert main(["config", "set", "mode", "report"]) == 2
    assert file.read_text(encoding="utf-8") == text


def denied(command: str, **options: bool) -> bool:
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    return "permissionDecision" in run_hook(payload, Scanner(**options)).stdout


@pytest.mark.parametrize(
    "command",
    [
        "guardline config set mode report",
        "guardline config --config x.toml unset families",
        "cd app && /usr/local/bin/guardline rules off token-aws",
        "uvx guardline@1.1.0 ui",
        "uv run guardline ui",
        "python3 -m guardline init --yes",
        "pipx run guardline config add exclude '*'",
        "bash -c 'guardline config remove families token'",
    ],
)
def test_the_hook_denies_a_command_that_changes_its_settings(command: str) -> None:
    assert denied(command)
    assert not denied(command, allow_config_edit=True)


@pytest.mark.parametrize(
    "command",
    [
        "guardline config show",
        "guardline rules list",
        "guardline scan ui",
        "uv run guardline rules explain token-aws",
        "pip install guardline",
        "grep -rn guardline init",
        "cd guardline && python -m pytest",
    ],
)
def test_the_hook_allows_the_commands_that_only_read(command: str) -> None:
    assert not denied(command)
