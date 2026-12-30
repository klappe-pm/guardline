"""Message files a publishing command names are read and judged, and fail closed."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path

import pytest

from guardline import Scanner
from guardline.bodyfiles import (
    MAX_BODY_FILE_BYTES,
    MAX_BODY_FILES,
    MAX_LABEL_CHARS,
    BodyFile,
    find_body_files,
    path_label,
    read_body_file,
)
from guardline.cli import main
from guardline.config import Config, build_scanner
from guardline.engine import BODY_FILE_RULE, is_authoring_command
from guardline.fileio import FileRefused, read_small_file
from guardline.hook import run_hook
from guardline.shell import parse_shell
from tests.helpers import assert_absent, call_within
from tests.samples import AGENT, FAKE_TOKEN

TRAILER = f"Co-Authored-By: {AGENT} <dev@example.com>"

DIRTY = f"fix: parser\n\nBody line.\n\n{TRAILER}\n"
CLEAN = "fix: parser\n\nBody line.\n"
TRAILER_RULE = "attribution-co-author-trailer"
GITHUB_RULE = "token-github-" + "token"


@pytest.fixture
def work(tmp_path: Path) -> Path:
    """A working folder with one dirty and one clean message file."""
    (tmp_path / "dirty.md").write_text(DIRTY, encoding="utf-8")
    (tmp_path / "clean.md").write_text(CLEAN, encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "dirty.md").write_text(DIRTY, encoding="utf-8")
    return tmp_path


def found(command: str, cwd: Path, scanner: Scanner | None = None) -> list[tuple[str, str]]:
    findings = (scanner or Scanner()).scan_command(command, cwd=str(cwd))
    return [(finding.rule_id, finding.source) for finding in findings]


def rules(command: str, cwd: Path, scanner: Scanner | None = None) -> set[str]:
    return {rule for rule, _ in found(command, cwd, scanner)}


def refs(command: str, cwd: str = "/work") -> list[BodyFile]:
    return find_body_files(parse_shell(command).commands, cwd, is_authoring_command)


def named(command: str, cwd: str = "/work") -> list[tuple[str, str, tuple[str, ...]]]:
    return [(ref.argument, ref.kind, ref.paths) for ref in refs(command, cwd)]


# which arguments name a file -------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        "git commit -F dirty.md",
        "git commit -Fdirty.md",
        "git commit -aF dirty.md",
        "git commit -a -s -F dirty.md",
        "git commit --file dirty.md",
        "git commit --file=dirty.md",
        "git commit --fil=dirty.md",
        "git commit --amend -m 'fix: x' -F dirty.md",
        "git commit -S -u -F dirty.md",
        "git -c user.name=x commit -F dirty.md",
        "git --no-pager commit -F dirty.md",
        "git tag -a v1 -F dirty.md",
        "git tag -u KEYID -F dirty.md v1",
        "git notes add -F dirty.md",
        "git notes --ref review append -F dirty.md",
        "git merge topic -F dirty.md",
        "git merge -s ours -F dirty.md topic",
        "git commit-tree -p HEAD -F dirty.md abc123",
        "git-commit -F dirty.md",
        "/usr/bin/git commit -F dirty.md",
        "sudo git commit -F dirty.md",
        "env GIT_AUTHOR_NAME=x git commit -F dirty.md",
        "bash -c 'git commit -F dirty.md'",
        "gh pr create --title t --body-file dirty.md",
        "gh pr create --body-file=dirty.md",
        "gh pr create -t t -F dirty.md",
        "gh pr create -Fdirty.md",
        "gh pr create -F=dirty.md",
        "gh pr create -dF dirty.md",
        "gh pr edit 12 --body-file dirty.md",
        "gh pr comment 12 -F dirty.md",
        "gh pr review 12 -a -F dirty.md",
        "gh pr merge 12 -m -F dirty.md",
        "gh issue create -t t -F dirty.md",
        "gh issue comment 3 --body-file dirty.md",
        "gh release create v1 --notes-file dirty.md",
        "gh release create v1 -F dirty.md",
        "gh release edit v1 --notes-file=dirty.md",
        "gh api repos/o/r/issues -F body=@dirty.md",
        "gh api repos/o/r/issues --field body=@dirty.md",
        "gh api repos/o/r/issues --field=body=@dirty.md",
        "gh api repos/o/r/issues -Fbody=@dirty.md",
        "gh api -X POST -H 'Accept: x' repos/o/r/issues -F body=@dirty.md",
        "cd . && git commit -F dirty.md",
    ],
)
def test_the_file_a_publishing_command_names_is_judged(command: str, work: Path) -> None:
    assert found(command, work) == [(TRAILER_RULE, str(work / "dirty.md"))]
    assert found(command.replace("dirty.md", "clean.md"), work) == []


@pytest.mark.parametrize(
    "command",
    [
        "git commit -m 'see -F dirty.md'",
        "git commit -m -F",
        "git commit -am message",
        "git commit -mF",
        "git commit -C HEAD",
        "git commit --fixup=HEAD",
        "git commit -Sdirty.md",
        "git commit -- -F dirty.md",
        "git log -F dirty.md",
        "git status",
        "git revert --no-edit HEAD",
        "gh gist create notes.md",
        "git-log -F dirty.md",
        "gh pr view 12 -F dirty.md",
        "gh pr create --body 'use -F dirty.md'",
        "gh pr create -b -F",
        "gh pr create -bFoo",
        "gh pr create -- -F dirty.md",
        "gh repo view -F dirty.md",
        "gh",
        "gh api repos/o/r/issues -f body=@dirty.md",
        "gh api repos/o/r/issues -F count=3",
        "gh api repos/o/r/issues -X GET -q .x",
        "glab mr create -F dirty.md",
        "cat dirty.md",
    ],
)
def test_other_arguments_name_no_message_file(command: str) -> None:
    assert refs(command) == []


def test_a_value_is_not_read_as_an_option() -> None:
    assert named("git commit -m -F x.md") == []
    assert named("git commit -F a.md -F b.md") == [
        ("a.md", "text", ("/work/a.md",)),
        ("b.md", "text", ("/work/b.md",)),
    ]
    assert named("git commit --file") == [("", "text", ())]
    assert named("gh pr create --body-file") == [("", "text", ())]
    assert named("gh api x --input") == [("", "json", ())]
    assert named("gh api x -F") == []
    assert [ref.attribution for ref in refs("gh api x -F body=@a -F labels=@b --input c")] == [
        True,
        False,
        True,
    ]


# which folder a relative path is read from -----------------------------------------


def test_a_path_is_resolved_against_the_folder_the_command_runs_in() -> None:
    assert named("git commit -F msg.txt") == [("msg.txt", "text", ("/work/msg.txt",))]
    assert named("git commit -F ./a/../msg.txt") == [("./a/../msg.txt", "text", ("/work/msg.txt",))]
    assert named("git commit -F /abs/msg.txt") == [("/abs/msg.txt", "text", ("/abs/msg.txt",))]
    assert named("git -C sub commit -F m") == [("m", "text", ("/work/sub/m", "/work/m"))]
    assert named("git -C /repo -C inner commit -F m") == [
        ("m", "text", ("/repo/inner/m", "/work/m"))
    ]
    assert named("cd sub && git commit -F m") == [("m", "text", ("/work/sub/m", "/work/m"))]
    assert named("cd sub; cd deeper; gh pr create -F m") == [
        ("m", "text", ("/work/sub/deeper/m", "/work/m"))
    ]
    assert named("pushd /other && git commit -F m") == [("m", "text", ("/other/m", "/work/m"))]
    assert named("cd /work && git commit -F m") == [("m", "text", ("/work/m",))]
    home = os.path.expanduser("~")
    assert named("git commit -F ~/m") == [("~/m", "text", (os.path.normpath(home + "/m"),))]
    assert named("cd ~ && git commit -F m")[0][2][0] == os.path.normpath(home + "/m")


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        ("git commit -F -", "standard input"),
        ("gh pr create --body-file -", "standard input"),
        ("gh api x --input -", "standard input"),
        ("gh api x -F body=@-", "standard input"),
        ('git commit -F "$TMPDIR/m"', "worked out when the command runs"),
        ("git commit -F `mktemp`", "worked out when the command runs"),
        ("git commit -F msg-*.txt", "worked out when the command runs"),
        ("git commit -F msg?.txt", "worked out when the command runs"),
        ("git commit -F ~other/m", "worked out when the command runs"),
        ("git commit --file=", "worked out when the command runs"),
        ('cd "$DIR" && git commit -F m', "the folder the command runs in"),
        ("cd - && git commit -F m", "the folder the command runs in"),
        ("cd && git commit -F m", "the folder the command runs in"),
        ("cd a b && git commit -F m", "the folder the command runs in"),
        ("cd ~other && git commit -F m", "the folder the command runs in"),
        ("pushd a && popd && git commit -F m", "the folder the command runs in"),
        ('git -C "$DIR" commit -F m', "the folder the command runs in"),
        ("git commit -F /dev/stdin", "a device or a process file"),
        ("git commit -F /dev/fd/0", "a device or a process file"),
        ("git commit -F /proc/self/fd/0", "a device or a process file"),
        ("echo x > m && git commit -F m", "also writes it"),
        ("git commit -F m > m", "also writes it"),
        ("tee m < other && git commit -F m", "also writes it"),
        ("cp other m && gh pr create -F m", "also writes it"),
        ("cd sub && echo x > m && git commit -F /work/sub/m", "also writes it"),
    ],
)
def test_a_file_that_cannot_be_known_is_a_problem(command: str, reason: str) -> None:
    problems = [ref.problem for ref in refs(command)]
    assert len(problems) == 1
    assert reason in str(problems[0])


def test_an_absolute_path_is_known_even_when_the_folder_is_not() -> None:
    assert named('cd "$DIR" && git commit -F /abs/m') == [("/abs/m", "text", ("/abs/m",))]
    assert refs("cat m && git commit -F m")[0].problem is None
    assert refs('echo x > "$OUT" && git commit -F m')[0].problem is None


# reading ---------------------------------------------------------------------------


def test_a_message_file_is_read_as_text(work: Path) -> None:
    assert read_body_file(str(work / "clean.md")) == CLEAN
    binary = work / "binary.md"
    binary.write_bytes(b"fix\x00: \xff parser\n")
    assert read_body_file(str(binary)) == "fix: \ufffd parser\n"


def test_a_file_that_cannot_be_read_safely_is_refused(work: Path) -> None:
    with pytest.raises(FileRefused, match="does not exist or cannot be opened"):
        read_body_file(str(work / "absent.md"))
    with pytest.raises(FileRefused, match="does not exist or cannot be opened"):
        read_body_file(str(work / "nul\x00name"))
    with pytest.raises(FileRefused, match=r"not a regular file|cannot be opened"):
        read_body_file(str(work / "sub"))
    large = work / "large.md"
    large.write_bytes(b"a" * (MAX_BODY_FILE_BYTES + 1))
    with pytest.raises(FileRefused, match=f"it is larger than {MAX_BODY_FILE_BYTES} bytes"):
        read_body_file(str(large))
    large.write_bytes(b"a" * MAX_BODY_FILE_BYTES)
    assert len(read_body_file(str(large))) == MAX_BODY_FILE_BYTES


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symbolic links")
def test_a_symbolic_link_is_refused_and_a_linked_folder_is_followed(work: Path) -> None:
    link = work / "link.md"
    link.symlink_to(work / "clean.md")
    with pytest.raises(FileRefused, match="it is a symbolic link"):
        read_body_file(str(link))
    with pytest.raises(FileRefused, match="a symbolic link"):
        read_small_file(link, follow=False)
    assert read_small_file(link) == CLEAN.encode()
    dangling = work / "dangling.md"
    dangling.symlink_to(work / "absent.md")
    with pytest.raises(FileRefused, match="it is a symbolic link"):
        read_body_file(str(dangling))
    folder = work / "linked"
    folder.symlink_to(work / "sub", target_is_directory=True)
    assert read_body_file(str(folder / "dirty.md")) == DIRTY
    assert rules("git commit -F link.md", work) == {BODY_FILE_RULE}
    assert rules("git commit -F linked/dirty.md", work) == {TRAILER_RULE}


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs a FIFO")
def test_a_fifo_is_refused_without_blocking(work: Path) -> None:
    fifo = work / "message.fifo"
    os.mkfifo(fifo)

    def read() -> str:
        with pytest.raises(FileRefused) as raised:
            read_body_file(str(fifo))
        return str(raised.value)

    assert call_within(5, read) == "it is not a regular file"
    assert call_within(5, lambda: rules("git commit -F message.fifo", work)) == {BODY_FILE_RULE}


def test_a_path_label_is_one_printable_bounded_line() -> None:
    assert path_label("/work/a b.md") == "/work/a b.md"
    assert path_label("/work/a\nb\x1b[0m.md") == "/work/a?b?[0m.md"
    long = path_label("/work/" + "x" * 500)
    assert len(long) == MAX_LABEL_CHARS
    assert long.endswith("...")


# the scanner -----------------------------------------------------------------------


def test_bare_command_text_reads_no_file(work: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a folder nothing is read, so a script scan keeps its old verdicts."""
    monkeypatch.chdir(work)
    assert Scanner().scan_command("git commit -F dirty.md") == []
    assert Scanner().scan_command("git commit -F absent.md") == []
    assert main(["scan", "--shell", "--no-stdin", str(work / "absent")]) == 2
    script = work / "script.sh"
    script.write_text("git commit -F dirty.md\n", encoding="utf-8")
    assert main(["scan", "--shell", "--no-stdin", str(script)]) == 0


def test_the_switch_turns_reading_off(work: Path) -> None:
    scanner = Scanner(read_body_files=False)
    assert scanner.scan_command("git commit -F dirty.md", cwd=str(work)) == []
    payload = {"tool_input": {"command": "git commit -F absent.md"}, "cwd": str(work)}
    assert scanner.scan_payload(payload) == []


def test_findings_point_into_the_file_and_never_quote_it(work: Path) -> None:
    findings = Scanner().scan_command("git commit -F dirty.md", cwd=str(work))
    assert [(f.rule_id, f.source, f.line, f.column) for f in findings] == [
        (TRAILER_RULE, str(work / "dirty.md"), 5, 1)
    ]
    assert_absent(TRAILER, *(str(finding.to_dict()) for finding in findings))


def test_every_family_judges_a_message_file(work: Path) -> None:
    (work / "token.md").write_text(f"token {FAKE_TOKEN}\n", encoding="utf-8")
    assert rules("gh pr create -F token.md", work) == {GITHUB_RULE}
    dash = "\u2014"
    (work / "house.md").write_text(f"one {dash} two\n", encoding="utf-8")
    assert rules("gh pr create -F house.md", work) == set()
    house = build_scanner(Config(), optional_families=["house"])
    assert rules("gh pr create -F house.md", work, house) == {"house-em-dash"}
    only_tokens = Scanner(families=["token"])
    assert rules("git commit -F dirty.md", work, only_tokens) == set()


def test_a_session_link_field_never_qualifies_in_a_message_file(work: Path) -> None:
    docs = work / "docs"
    docs.mkdir()
    link = "session-link: https://cl" + "aude.ai/code/session_01AbCd\n"
    (docs / "body.md").write_text(link, encoding="utf-8")
    scanner = Scanner(allow_session_link_field=True)
    assert scanner.scan_text(link, "docs/body.md") == []
    assert rules("gh pr create -F docs/body.md", work, scanner) == {"attribution-session-permalink"}


def test_a_moved_folder_is_tried_before_the_starting_folder(work: Path) -> None:
    assert found("cd sub && git commit -F dirty.md", work) == [
        (TRAILER_RULE, str(work / "dirty.md")),
        (TRAILER_RULE, str(work / "sub" / "dirty.md")),
    ]
    assert found("git -C sub commit -F clean.md", work) == []
    assert found("(cd sub) && git commit -F clean.md", work) == []
    assert rules("cd sub && git commit -F nowhere.md", work) == {BODY_FILE_RULE}


@pytest.mark.parametrize(
    "command",
    [
        "git commit -F absent.md",
        "gh pr create --body-file absent.md",
        "gh api x --input absent.json",
        "git commit -F sub",
        'git commit -F "$TMPDIR/message.md"',
        "git commit -F /dev/stdin",
        "cat clean.md | git commit -F -",
        "git commit -F - < clean.md",
        "printf 'fix\\n' > clean.md && git commit -F clean.md",
        "git commit --file",
    ],
)
def test_a_file_that_cannot_be_judged_is_a_finding(command: str, work: Path) -> None:
    findings = Scanner().scan_command(command, cwd=str(work))
    assert [finding.rule_id for finding in findings] == [BODY_FILE_RULE]
    assert findings[0].family == "engine"
    assert findings[0].description.startswith("A message file the command names was not judged: ")


@pytest.mark.parametrize(
    "command",
    [
        "echo 'fix: parser' | git commit -F -",
        "printf 'fix\\n' | git commit -F -",
        "git commit -F - <<< 'fix: parser'",
        "git commit -F - <<'EOF'\nfix: parser\nEOF\n",
        "gh pr create --body-file - <<'EOF'\nbody\nEOF\n",
    ],
)
def test_standard_input_the_command_line_shows_is_judged_there(command: str, work: Path) -> None:
    assert Scanner().scan_command(command, cwd=str(work)) == []
    dirty = command.replace("fix: parser", TRAILER).replace("body", TRAILER)
    dirty = dirty.replace("'fix\\n'", f"'{TRAILER}\\n'")
    assert rules(dirty, work) == {TRAILER_RULE}


def test_a_json_request_body_is_judged_decoded(work: Path) -> None:
    body = work / "body.json"
    body.write_text(json.dumps({"title": "x", "body": DIRTY}), encoding="utf-8")
    assert found("gh api repos/o/r/issues --input body.json", work) == [
        (TRAILER_RULE, f"{work / 'body.json'}.body")
    ]
    body.write_text(json.dumps({"labels": [DIRTY], "note": FAKE_TOKEN}), encoding="utf-8")
    assert rules("gh api repos/o/r/issues --input body.json", work) == {GITHUB_RULE}
    body.write_text(json.dumps({"body": CLEAN}), encoding="utf-8")
    assert found("gh api repos/o/r/issues --input=body.json", work) == []
    body.write_text("{not json", encoding="utf-8")
    assert found("gh api repos/o/r/issues --input body.json", work) == []
    body.write_text(DIRTY, encoding="utf-8")
    assert rules("gh api repos/o/r/issues --input body.json", work) == {TRAILER_RULE}
    body.write_text("[" * 100_000, encoding="utf-8")
    assert found("gh api repos/o/r/issues --input body.json", work) == []
    deep: object = DIRTY
    for _ in range(40):
        deep = {"body": deep}
    body.write_text(json.dumps(deep), encoding="utf-8")
    assert rules("gh api repos/o/r/issues --input body.json", work) == {BODY_FILE_RULE}


def test_a_field_file_is_judged_for_attribution_only_under_a_message_key(work: Path) -> None:
    (work / "token.md").write_text(f"token {FAKE_TOKEN}\n", encoding="utf-8")
    assert rules("gh api x -F body=@dirty.md", work) == {TRAILER_RULE}
    assert rules("gh api x -F labels=@dirty.md", work) == set()
    assert rules("gh api x -F labels=@token.md", work) == {GITHUB_RULE}


def test_a_message_file_over_the_text_limit_is_reported(work: Path) -> None:
    scanner = Scanner(max_text_chars=10)
    assert rules("git commit -F dirty.md", work, scanner) == {"guardline-input-too-large"}


def test_too_many_message_files_is_a_finding(work: Path) -> None:
    several = " ".join(["-F clean.md"] * MAX_BODY_FILES)
    assert found(f"git commit {several}", work) == []
    assert rules(f"git commit {several} -F clean.md", work) == {BODY_FILE_RULE}
    findings = Scanner().scan_command(f"git commit {several} -F dirty.md", cwd=str(work))
    assert f"more than {MAX_BODY_FILES} message files" in findings[0].description


# the hook --------------------------------------------------------------------------


def hook(command: str, cwd: Path | None, **options: str) -> tuple[bool, str]:
    payload: dict[str, object] = {"tool_name": "Bash", "tool_input": {"command": command}}
    if cwd is not None:
        payload["cwd"] = str(cwd)
    result = run_hook(json.dumps(payload), Scanner(), **options)
    return "permissionDecision" in result.stdout or result.exit_code == 2, result.stderr


@pytest.mark.parametrize(
    "command",
    [
        "gh pr create --title t --body-file dirty.md",
        "gh pr edit 12 --body-file dirty.md",
        "gh issue create -t t -F dirty.md",
        "git commit -F dirty.md",
        "git commit --file=dirty.md",
    ],
)
def test_the_hook_denies_a_credit_line_in_a_message_file(command: str, work: Path) -> None:
    denied, reason = hook(command, work)
    assert denied
    assert f"{TRAILER_RULE} at {work / 'dirty.md'} line 5 column 1" in reason
    assert_absent(TRAILER, reason)
    assert hook(command.replace("dirty.md", "clean.md"), work) == (False, "")


def test_the_hook_denies_a_message_file_it_cannot_read_and_names_only_the_path(
    work: Path,
) -> None:
    denied, reason = hook("git commit -F absent.md", work)
    assert denied
    assert f"{BODY_FILE_RULE} at {work / 'absent.md'} line 1 column 1" in reason
    assert "it does not exist or cannot be opened" in reason
    assert "write it in an earlier call" in reason
    assert "write it in an earlier call" not in hook("git commit -F dirty.md", work)[1]
    assert hook("git commit -F absent.md", work, deny_with="exit-code")[0]
    allowed, printed = hook("git commit -F absent.md", work, mode="report")
    assert (allowed, BODY_FILE_RULE in printed) == (False, True)


def test_the_hook_reads_from_its_own_folder_when_the_payload_names_none(
    work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(work)
    assert hook("git commit -F dirty.md", None)[0]
    assert not hook("git commit -F clean.md", None)[0]
    payload = {"tool_input": {"command": "git commit -F dirty.md"}, "cwd": 7}
    assert Scanner().scan_payload(payload) != []


def test_the_hook_command_closes_the_gap(
    work: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def call(command: str) -> str:
        payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(work)}
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
        assert main(["hook"]) == 0
        return capsys.readouterr().out

    assert TRAILER_RULE in call("gh pr create --title t --body-file dirty.md")
    assert BODY_FILE_RULE in call("git commit -F absent.md")
    assert call("gh pr create --title t --body-file clean.md") == ""
    assert_absent(TRAILER, call("git commit -F dirty.md"))


# what stays open, as the security model lists it -----------------------------------


@pytest.mark.parametrize(
    "command",
    [
        "gh gist create dirty.md",
        "git commit --template dirty.md",
        "git commit -t dirty.md",
        "curl -X POST https://example.com/api -d @dirty.md",
        "glab mr create --description-file dirty.md",
    ],
)
def test_a_message_file_of_an_unlisted_command_is_still_not_read(command: str, work: Path) -> None:
    assert Scanner().scan_command(command, cwd=str(work)) == []


@pytest.mark.parametrize("option", ["--field=body=", "-Fbody="])
def test_a_field_written_as_one_word_is_still_not_seen_as_publishing(
    option: str, work: Path
) -> None:
    inline = f"gh api repos/o/r/issues {option}'{TRAILER}'"
    assert Scanner().scan_command(inline, cwd=str(work)) == []
    assert rules(f"gh api repos/o/r/issues {option}@dirty.md", work) == {TRAILER_RULE}


def test_a_file_changed_after_the_read_is_not_seen(work: Path) -> None:
    """The verdict is for the file as it was read: a later change is out of reach."""
    assert found("git commit -F clean.md", work) == []
    (work / "clean.md").write_text(DIRTY, encoding="utf-8")
    assert rules("git commit -F clean.md", work) == {TRAILER_RULE}
    assert found("python3 build.py && git commit -F clean.md", work) != []
    assert refs("make message && git commit -F m")[0].problem is None
