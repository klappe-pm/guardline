"""``guardline ci``: the added lines and each commit message of one run, and the commit range."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from guardline import Scanner
from guardline.cicheck import message_scanner, scan_messages, without_excluded
from guardline.cli import main
from guardline.diffscan import AddedFile, git_diff
from guardline.errors import GuardlineError
from guardline.gitrange import (
    CommitRange,
    commit_label,
    commit_messages,
    empty_tree,
    is_missing,
    resolve_commit,
    resolve_range,
)
from tests.gitrepo import SCISSORS_LINE, commit, git, init
from tests.helpers import assert_absent
from tests.samples import FAKE_TOKEN, PERMALINK, TRAILER

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")

ZERO = "0" * 40


@pytest.fixture(autouse=True)
def no_github_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hide the event of the CI job that runs this suite."""
    for name in ("GITHUB_EVENT_PATH", "GITHUB_EVENT_NAME", "GITHUB_ACTIONS"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository whose first commit already holds a trailer, in a file and in its message."""
    root = init(tmp_path / "repo")
    commit(root, f"base\n\n{TRAILER}\n", {"keep.txt": f"old\n{TRAILER}\n"})
    return root


def run_ci(repo: Path, capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str, str]:
    code = main(["ci", "--repo", str(repo), "--no-config", *args])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def only_from(out: str, prefix: str) -> bool:
    """Return True when there is output and every line of it starts with ``prefix``."""
    lines = out.splitlines()
    return bool(lines) and all(line.startswith(prefix) for line in lines)


# the two scans ------------------------------------------------------------------------


def test_a_clean_range_passes_and_prints_nothing(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = git(repo, "rev-parse", "HEAD")
    commit(repo, "feat: add notes\n", {"notes.txt": "plain\n"})
    assert run_ci(repo, capsys, "--base", base) == (0, "", "")


def test_an_added_line_is_reported_at_its_file_and_line(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = git(repo, "rev-parse", "HEAD")
    commit(repo, "feat: settings\n", {"settings.py": f"a = 1\nkey = '{FAKE_TOKEN}'\n"})
    code, out, err = run_ci(repo, capsys, "--base", base)
    assert code == 1
    assert "settings.py:2:" in out
    assert "token-github-token" in out
    assert_absent(FAKE_TOKEN, out, err)


def test_a_commit_message_is_reported_with_its_commit(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = git(repo, "rev-parse", "HEAD")
    bad = commit(repo, f"fix: parser\n\n{TRAILER}\n")
    commit(repo, "docs: readme\n")
    code, out, _ = run_ci(repo, capsys, "--base", base)
    assert code == 1
    assert only_from(out, f"commit {bad[:12]}:3:")
    assert out.startswith(f"commit {bad[:12]}:3:1: attribution-co-author-trailer ")


def test_content_and_messages_before_the_base_are_not_reported(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = git(repo, "rev-parse", "HEAD")
    commit(repo, "feat: more\n", {"keep.txt": f"old\n{TRAILER}\nnew line\n"})
    assert run_ci(repo, capsys, "--base", base)[0] == 0


def test_a_scissors_line_in_one_message_does_not_hide_another(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The joined file passes ``scan --commit-msg``; ``ci`` still reports the hidden commit."""
    base = git(repo, "rev-parse", "HEAD")
    hidden = commit(repo, f"fix: parser\n\n{TRAILER}\n")
    commit(repo, f"docs: notes\n\n{SCISSORS_LINE}\ntext below the line\n")
    joined = tmp_path / "messages.txt"
    joined.write_text(git(repo, "log", "--format=%B", f"{base}..HEAD") + "\n", encoding="utf-8")
    assert main(["scan", "--no-config", "--no-stdin", "--commit-msg", str(joined)]) == 0
    capsys.readouterr()
    code, out, _ = run_ci(repo, capsys, "--base", base)
    assert code == 1
    assert f"commit {hidden[:12]}:3:1: attribution-co-author-trailer" in out


def test_a_credit_below_a_scissors_line_of_a_stored_message_is_reported(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = git(repo, "rev-parse", "HEAD")
    bad = commit(repo, f"docs: notes\n\n{SCISSORS_LINE}\n{TRAILER}\n")
    code, out, _ = run_ci(repo, capsys, "--base", base)
    assert (code, f"commit {bad[:12]}:4:1:" in out) == (1, True)


def test_report_mode_prints_and_exits_zero(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base = git(repo, "rev-parse", "HEAD")
    commit(repo, f"fix: parser\n\n{TRAILER}\n")
    code, out, _ = run_ci(repo, capsys, "--base", base, "--mode", "report")
    assert (code, "attribution-co-author-trailer" in out) == (0, True)


def test_json_output_lists_both_kinds_of_finding(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = git(repo, "rev-parse", "HEAD")
    bad = commit(repo, f"fix: parser\n\n{TRAILER}\n", {"settings.py": f"key = '{FAKE_TOKEN}'\n"})
    code, out, _ = run_ci(repo, capsys, "--base", base, "--format", "json")
    document = json.loads(out)
    assert (code, document["blocked"]) == (1, True)
    sources = list(dict.fromkeys(f["source"] for f in document["findings"]))
    assert sources == ["settings.py", f"commit {bad[:12]}"]


def test_the_head_option_ends_the_range_early(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = git(repo, "rev-parse", "HEAD")
    middle = commit(repo, "feat: one\n", {"one.txt": "one\n"})
    commit(repo, f"feat: two\n\n{TRAILER}\n", {"two.txt": f"{TRAILER}\n"})
    assert run_ci(repo, capsys, "--base", base, "--head", middle)[0] == 0
    assert run_ci(repo, capsys, "--base", base)[0] == 1


def test_a_path_list_limits_the_files_but_not_the_messages(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = git(repo, "rev-parse", "HEAD")
    bad = commit(repo, f"feat: two\n\n{TRAILER}\n", {"a.txt": f"{TRAILER}\n", "b.txt": "fine\n"})
    code, out, _ = run_ci(repo, capsys, "--base", base, "--", "b.txt")
    assert code == 1
    assert "a.txt" not in out
    assert f"commit {bad[:12]}" in out


def test_exceptions_for_documents_never_reach_a_commit_message(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = git(repo, "rev-parse", "HEAD")
    fenced = commit(repo, f"docs: quote\n\n```text\n{TRAILER}\n```\n")
    linked = commit(repo, f"docs: link\n\nsession-link: {PERMALINK}\n")
    code, out, _ = run_ci(
        repo, capsys, "--base", base, "--allow-fenced-attribution", "--allow-session-link-field"
    )
    assert code == 1
    assert f"commit {fenced[:12]}:4:1: attribution-co-author-trailer" in out
    assert f"commit {linked[:12]}:3:" in out


def test_the_message_scanner_leaves_the_given_scanner_alone() -> None:
    scanner = Scanner(allow_fenced_attribution=True, allow_session_link_field=True)
    strict = message_scanner(scanner)
    assert (strict.allow_fenced_attribution, strict.allow_session_link_field) == (False, False)
    assert (scanner.allow_fenced_attribution, scanner.allow_session_link_field) == (True, True)
    assert strict.rules == scanner.rules


def test_scan_messages_judges_each_message_alone() -> None:
    findings = scan_messages(Scanner(), [("a" * 40, "fine\n"), ("b" * 40, f"x\n\n{TRAILER}\n")])
    assert {(f.source, f.line) for f in findings} == {(commit_label("b" * 40), 3)}


def test_a_configuration_with_no_text_rule_is_an_error(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = run_ci(repo, capsys, "--base", "HEAD", "--family", "env-dump")
    assert code == 2
    assert "no active rule judges text" in err


# the configured exclude list ----------------------------------------------------------


def test_without_excluded_matches_the_whole_path_and_the_file_name() -> None:
    added = [
        AddedFile("docs/guide.md", (1,), ("x",)),
        AddedFile("vendor/lib/a.py", (1,), ("x",)),
        AddedFile("src/a.py", (1,), ("x",)),
    ]
    assert without_excluded(added, []) == added
    assert [f.path for f in without_excluded(added, ["*.md", "vendor/*"])] == ["src/a.py"]


@pytest.mark.parametrize("command", ["ci", "diff"])
def test_the_configured_exclude_list_applies_and_combines_with_the_command_line(
    command: str, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = git(repo, "rev-parse", "HEAD")
    files = {name: f"{TRAILER}\n" for name in ("samples/a.txt", "quoted/b.txt", "src/c.txt")}
    commit(repo, "feat: files\n", {"guardline.toml": 'exclude = ["samples/*"]\n', **files})
    argv = [command, "--repo", str(repo), "--base", base]
    assert main(argv) == 1
    out = capsys.readouterr().out
    assert ("samples/a.txt" in out, "quoted/b.txt" in out, "src/c.txt" in out) == (
        False,
        True,
        True,
    )
    assert main([*argv, "--", ":(exclude)quoted/b.txt"]) == 1
    out = capsys.readouterr().out
    assert ("samples/a.txt" in out, "quoted/b.txt" in out, "src/c.txt" in out) == (
        False,
        False,
        True,
    )
    assert main([*argv, "--", ":(exclude)quoted/b.txt", ":(exclude)src/c.txt"]) == 0
    capsys.readouterr()
    assert main([*argv, "--no-config", "--", ":(exclude)quoted", ":(exclude)src"]) == 1
    assert "samples/a.txt" in capsys.readouterr().out


def test_diff_staged_reads_the_configured_exclude_list(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / "guardline.toml").write_text('exclude = ["*.lock"]\n', encoding="utf-8")
    (repo / "deps.lock").write_text(f"{TRAILER}\n", encoding="utf-8")
    git(repo, "add", "deps.lock")
    assert main(["diff", "--repo", str(repo), "--staged"]) == 0
    assert main(["diff", "--repo", str(repo), "--staged", "--no-config"]) == 1
    capsys.readouterr()


# the base commit ----------------------------------------------------------------------


def test_is_missing_knows_an_absent_an_empty_and_an_all_zero_base() -> None:
    assert [is_missing(value) for value in (None, "", ZERO, "0" * 64)] == [True] * 4
    assert not is_missing("0" * 39 + "1")
    assert not is_missing("main")


def branch_with_remote_main(repo: Path) -> str:
    """Record the first commit as ``origin/main`` and add one commit on a new branch."""
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "checkout", "-q", "-b", "work")
    return commit(repo, f"feat: work\n\n{TRAILER}\n", {"work.txt": "plain\n"})


@pytest.mark.parametrize("base", [ZERO, ""])
def test_a_missing_base_falls_back_to_the_commits_not_on_the_default_branch(
    base: str, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first = git(repo, "rev-parse", "HEAD")
    work = branch_with_remote_main(repo)
    assert resolve_range(repo, base) == CommitRange(first, work)
    code, out, _ = run_ci(repo, capsys, "--base", base)
    assert code == 1
    assert only_from(out, f"commit {work[:12]}:")


def test_no_base_at_all_falls_back_the_same_way(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    work = branch_with_remote_main(repo)
    code, out, _ = run_ci(repo, capsys)
    assert (code, only_from(out, f"commit {work[:12]}:")) == (1, True)


def test_the_default_ref_option_names_another_branch(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    git(repo, "update-ref", "refs/remotes/origin/trunk", "HEAD")
    commit(repo, "feat: clean work\n", {"work.txt": "plain\n"})
    assert run_ci(repo, capsys, "--default-ref", "origin/trunk")[0] == 0
    assert run_ci(repo, capsys)[0] == 1


def test_without_the_default_branch_the_whole_history_is_scanned(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first = git(repo, "rev-parse", "HEAD")
    assert resolve_range(repo, ZERO) == CommitRange(None, first)
    code, out, _ = run_ci(repo, capsys, "--base", ZERO)
    assert code == 1
    assert "keep.txt:2:1:" in out
    assert f"commit {first[:12]}:3:1:" in out


def test_a_default_branch_that_holds_the_head_means_the_whole_history(repo: Path) -> None:
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    assert resolve_range(repo, ZERO).base is None


def test_a_branch_with_no_shared_history_means_the_whole_history(repo: Path) -> None:
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "checkout", "-q", "--orphan", "alone")
    head = commit(repo, "feat: alone\n")
    assert resolve_range(repo, None) == CommitRange(None, head)


def test_a_sha256_repository_has_its_own_empty_tree_and_zero_id(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    try:
        root = init(tmp_path / "wide", "--object-format=sha256")
    except subprocess.CalledProcessError:
        pytest.skip("this git cannot create a SHA-256 repository")
    head = commit(root, "feat: start\n", {"a.txt": f"{TRAILER}\n"})
    assert (len(head), len(empty_tree(root))) == (64, 64)
    code, out, _ = run_ci(root, capsys, "--base", "0" * 64)
    assert (code, "a.txt:1:1:" in out) == (1, True)


# fail closed --------------------------------------------------------------------------


def test_a_base_that_is_not_in_the_repository_is_an_error(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, err = run_ci(repo, capsys, "--base", "1" * 40)
    assert (code, out) == (2, "")
    assert "cannot resolve the base commit" in err


def test_a_head_that_is_not_in_the_repository_is_an_error(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = run_ci(repo, capsys, "--base", "HEAD", "--head", "no-such-branch")
    assert code == 2
    assert "cannot resolve the head commit" in err


def test_a_directory_that_is_not_a_repository_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = run_ci(tmp_path, capsys, "--base", ZERO)
    assert code == 2
    assert "cannot resolve the head commit" in err


def test_an_empty_tree_git_cannot_name_is_an_error(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess([], 1, "", "")

    monkeypatch.setattr(subprocess, "run", fake)
    with pytest.raises(GuardlineError, match="empty tree"):
        empty_tree(repo)


@pytest.mark.parametrize("option", ["--base", "--head", "--default-ref"])
def test_a_revision_that_looks_like_an_option_is_refused(
    option: str, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = run_ci(repo, capsys, f"{option}=--output=x")
    assert code == 2
    assert "must not start with a dash" in err


def test_a_shallow_clone_is_an_error(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(repo, "feat: two\n", {"two.txt": "two\n"})
    commit(repo, "feat: three\n", {"three.txt": "three\n"})
    shallow = tmp_path / "shallow"
    git(tmp_path, "clone", "-q", "--depth", "1", repo.as_uri(), str(shallow))
    code, out, err = run_ci(shallow, capsys, "--base", "HEAD")
    assert (code, out) == (2, "")
    assert "shallow clone" in err


def test_git_diff_takes_a_head_only_with_a_base(repo: Path) -> None:
    base = git(repo, "rev-parse", "HEAD")
    head = commit(repo, "feat: more\n", {"more.txt": "more\n"})
    (repo / "untracked-change.txt").write_text("x\n", encoding="utf-8")
    assert "more.txt" in git_diff(repo, base=base, head=head)
    with pytest.raises(GuardlineError, match="needs a base"):
        git_diff(repo, head=head)
    with pytest.raises(GuardlineError, match="must not start with a dash"):
        git_diff(repo, base=base, head="--output=x")


def test_resolve_commit_names_a_commit_or_nothing(repo: Path) -> None:
    head = git(repo, "rev-parse", "HEAD")
    assert resolve_commit(repo, "HEAD") == head
    assert resolve_commit(repo, "main") == head
    assert resolve_commit(repo, "no-such-branch") is None
    assert resolve_commit(repo, git(repo, "rev-parse", "HEAD^{tree}")) is None


def test_commit_messages_fail_on_a_range_git_cannot_read(repo: Path) -> None:
    with pytest.raises(GuardlineError, match="git log failed"):
        commit_messages(repo, CommitRange("1" * 40, git(repo, "rev-parse", "HEAD")))


def test_commit_messages_refuse_output_that_is_not_a_commit_list(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess([], 0, "not a commit\nmessage\n\x00", "")

    monkeypatch.setattr(subprocess, "run", fake)
    with pytest.raises(GuardlineError, match="not a commit"):
        commit_messages(repo, CommitRange(None, "a" * 40))


def test_a_missing_git_binary_is_an_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def boom(*args: object, **kwargs: object) -> None:
        raise FileNotFoundError("git")

    monkeypatch.setattr(subprocess, "run", boom)
    with pytest.raises(GuardlineError, match="cannot run git"):
        resolve_range(tmp_path, None)


def test_messages_keep_their_text_under_signature_and_encoding_settings(repo: Path) -> None:
    git(repo, "config", "log.showSignature", "true")
    git(repo, "config", "i18n.logOutputEncoding", "ISO-8859-1")
    head = commit(repo, "feat: caf\u00e9\n\nbody\n")
    messages = commit_messages(repo, CommitRange(f"{head}^", head))
    assert messages == [(head, "feat: caf\u00e9\n\nbody\n")]


# the base from the event --------------------------------------------------------------


def event_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str) -> Path:
    path = tmp_path / "event.json"
    path.write_text(text, encoding="utf-8")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(path))
    return path


@pytest.mark.parametrize("shape", ["pull_request", "push"])
def test_the_base_comes_from_the_event_when_no_option_names_it(
    shape: str,
    repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    base = git(repo, "rev-parse", "HEAD")
    commit(repo, "feat: clean\n", {"new.txt": "plain\n"})
    payload = {"pull_request": {"base": {"sha": base}}} if shape == "pull_request" else {}
    payload["before"] = base if shape == "push" else "1" * 40
    event_file(tmp_path, monkeypatch, json.dumps(payload))
    assert run_ci(repo, capsys)[0] == 0
    assert run_ci(repo, capsys, "--base", ZERO)[0] == 1


def test_an_event_with_no_base_falls_back(
    repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    work = branch_with_remote_main(repo)
    event_file(tmp_path, monkeypatch, json.dumps({"before": 7, "pull_request": "none"}))
    code, out, _ = run_ci(repo, capsys)
    assert (code, only_from(out, f"commit {work[:12]}:")) == (1, True)


def test_an_event_file_that_cannot_be_read_is_an_error(
    repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    event_file(tmp_path, monkeypatch, "{ not json")
    code, out, err = run_ci(repo, capsys)
    assert (code, out) == (2, "")
    assert "cannot read the event file" in err
    assert run_ci(repo, capsys, "--base", "HEAD")[0] == 0
