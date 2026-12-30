"""Adding guardline's commands to MacBolt without touching anything else in its file."""

from __future__ import annotations

import json
import stat
from pathlib import Path

import pytest

from guardline import macbolt
from guardline.cli import main

OWN = """[
  { "title": "Deploy",   "children": [
      {"title": "\\u26a0 Tag <version>", "command": "git tag <version>", "runsIn": "home"} ] },
  {"title": "-"}
]
"""


@pytest.fixture(autouse=True)
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv(macbolt.FOLDER_VARIABLE, str(tmp_path))
    monkeypatch.setattr(macbolt, "guardline_executable", lambda: ("/opt/my tools/guardline", True))
    return tmp_path


def write(folder: Path, text: str) -> Path:
    file = folder / "commands.json"
    file.write_text(text, encoding="utf-8")
    file.chmod(0o600)
    return file


def test_without_apply_it_shows_the_change_and_writes_nothing(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    file = write(folder, OWN)
    assert main(["macbolt"]) == 0
    shown = capsys.readouterr().out
    assert "Open The Settings Page" in shown
    assert "Nothing written" in shown
    assert file.read_text(encoding="utf-8") == OWN
    assert [item.name for item in folder.iterdir()] == ["commands.json"]


@pytest.mark.parametrize("text", [OWN, "[]", "[\n]\n", '[{"title": "One", "command": "ls"}]'])
def test_apply_then_remove_gives_the_same_commands_back(text: str, folder: Path) -> None:
    file = write(folder, text)
    assert main(["macbolt", "--apply"]) == 0
    changed = file.read_text(encoding="utf-8")
    *others, ours = json.loads(changed)
    assert others == json.loads(text)
    assert ours["managedBy"] == "guardline"
    assert ours["children"][0]["command"] == "'/opt/my tools/guardline' ui"
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    assert main(["macbolt", "--apply"]) == 0
    assert file.read_text(encoding="utf-8") == changed
    assert main(["macbolt", "--remove", "--apply"]) == 0
    assert json.loads(file.read_text(encoding="utf-8")) == json.loads(text)


def test_the_text_of_the_other_commands_is_kept(folder: Path) -> None:
    file = write(folder, OWN)
    assert main(["macbolt", "--apply"]) == 0
    assert file.read_text(encoding="utf-8").startswith(OWN.rstrip("]\n"))
    assert main(["macbolt", "--remove", "--apply"]) == 0
    assert file.read_text(encoding="utf-8") == OWN


@pytest.mark.parametrize("place", [0, 1, 2])
def test_an_old_group_is_replaced_or_removed_where_it_stands(place: int, folder: Path) -> None:
    others = [{"title": "A", "command": "a"}, {"title": "B", "command": "b"}]
    old = {"title": "Renamed", "managedBy": "guardline", "children": []}
    text = json.dumps([*others[:place], old, *others[place:]], indent=4)
    file = write(folder, text)
    assert main(["macbolt", "--apply"]) == 0
    assert json.loads(file.read_text(encoding="utf-8"))[place]["title"] == "Guardline"
    assert main(["macbolt", "--remove", "--apply"]) == 0
    assert json.loads(file.read_text(encoding="utf-8")) == others


def test_a_backup_is_saved_before_the_write(folder: Path) -> None:
    write(folder, OWN)
    assert main(["macbolt", "--apply"]) == 0
    assert main(["macbolt", "--remove", "--apply"]) == 0
    backup, second = sorted(folder.glob("commands.json.before-guardline-*"))
    assert "managedBy" in second.read_text(encoding="utf-8")
    assert backup.read_text(encoding="utf-8") == OWN
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600


def test_no_backup_means_no_write(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = write(folder, OWN)

    def full(*_: object) -> int:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(macbolt.os, "open", full)
    assert main(["macbolt", "--apply"]) == 2
    assert file.read_text(encoding="utf-8") == OWN


@pytest.mark.parametrize(
    "text",
    [
        "{}",
        "[",
        "not json",
        '[{"title": "Guardline", "children": []}]',
        '[{"managedBy": "guardline"}, {"managedBy": "guardline"}]',
        "[]\r\n",
    ],
)
def test_a_file_it_cannot_change_safely_is_left_alone(text: str, folder: Path) -> None:
    file = write(folder, "")
    file.write_bytes(text.encode())
    assert main(["macbolt", "--apply"]) == 2
    assert file.read_bytes() == text.encode()
    assert len(list(folder.iterdir())) == 1


def test_a_missing_file_is_not_created(folder: Path) -> None:
    assert main(["macbolt", "--apply"]) == 2
    assert list(folder.iterdir()) == []


def test_a_symbolic_link_is_refused(folder: Path) -> None:
    (folder / "real.json").write_text("[]", encoding="utf-8")
    (folder / "commands.json").symlink_to(folder / "real.json")
    assert main(["macbolt", "--apply"]) == 2
    assert (folder / "real.json").read_text(encoding="utf-8") == "[]"


def test_macbolt_can_run_every_command_as_written() -> None:
    group = macbolt.command_group("/usr/local/bin/guardline")
    for item in group["children"]:
        # MacBolt asks for a value where it sees a name in angle brackets.
        assert "<" not in item["command"]
        assert item["report"] is False
    assert not {"off", "remove", "unset"} & {
        word for item in group["children"] for word in item["command"].split()
    }
