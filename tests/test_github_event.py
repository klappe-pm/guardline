"""``guardline github-event``: the text a pull request, a push or a comment published."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from guardline import Scanner, builtin_rules
from guardline.cli import main
from guardline.github_event import (
    EVENTS,
    EventError,
    check_event,
    event_base,
    read_event,
    scan_surface,
    unfenced_lines,
)
from tests.gitrepo import SCISSORS_LINE, commit, git, init
from tests.helpers import assert_absent
from tests.samples import FAKE_TOKEN, FOOTER, PERMALINK, TRAILER

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")

ZERO = "0" * 40
ATTRIBUTION = Scanner(families=("attribution",))
COMMENT_LINK = "https://github.com/example/project/pull/7#issuecomment-1"


@pytest.fixture(autouse=True)
def no_github_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hide the event of the CI job that runs this suite."""
    for name in ("GITHUB_EVENT_PATH", "GITHUB_EVENT_NAME", "GITHUB_ACTIONS"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = init(tmp_path / "repo")
    commit(root, f"base\n\n{TRAILER}\n", {"keep.txt": "old\n"})
    return root


def run_event(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    name: str,
    payload: Any,
    *args: str,
    repo: Path | None = None,
) -> tuple[int, str, str]:
    event = tmp_path / "event.json"
    event.write_text(payload if isinstance(payload, str) else json.dumps(payload), "utf-8")
    where = ["--repo", str(repo)] if repo else []
    options = ["--event-file", str(event), "--event-name", name, "--no-config", *where, *args]
    code = main(["github-event", *options])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def new_branch_push(*messages: str) -> dict[str, Any]:
    """A push that creates a branch: no base, so the event's own commit list is read."""
    commits = [
        {"id": str(index) * 40, "message": text, "distinct": True}
        for index, text in enumerate(messages, start=1)
    ]
    return {"before": ZERO, "after": commits[-1]["id"], "commits": commits}


# the cases of the script this command replaces ---------------------------------------


def test_every_attribution_rule_example_is_a_hit_in_a_commit_and_in_a_comment(
    tmp_path: Path,
) -> None:
    for rule in builtin_rules():
        if rule.family != "attribution":
            continue
        pushed = check_event(ATTRIBUTION, "push", new_branch_push(rule.example_fires), tmp_path)
        assert pushed.findings, rule.id
        comment = {"comment": {"body": rule.example_fires}}
        assert check_event(ATTRIBUTION, "issue_comment", comment, tmp_path).findings, rule.id


def test_a_clean_commit_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    payload = new_branch_push("feat(site): add consulting pages")
    code, out, err = run_event(capsys, tmp_path, "push", payload)
    assert (code, out) == (0, "")
    assert err == "guardline: 1 place(s) checked, 0 finding(s)\n"


def test_attribution_in_a_commit_and_in_a_comment_is_blocked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = run_event(capsys, tmp_path, "push", new_branch_push(f"fix: x\n\n{TRAILER}"))
    assert code == 1
    assert out.startswith(f"commit {'1' * 12}:3:1: attribution-co-author-trailer ")
    code, out, _ = run_event(capsys, tmp_path, "issue_comment", {"comment": {"body": TRAILER}})
    assert code == 1
    assert out.startswith("issue_comment.body:1:1: attribution-co-author-trailer ")


def test_a_closed_quote_in_a_comment_is_exempt_and_an_open_one_is_not(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    closed = {"comment": {"body": f"```text\n{TRAILER}\n```"}}
    assert run_event(capsys, tmp_path, "issue_comment", closed)[0] == 0
    unclosed = {"comment": {"body": f"```text\n{TRAILER}"}}
    assert run_event(capsys, tmp_path, "issue_comment", unclosed)[0] == 1


def test_a_commit_message_gets_no_fence_exemption(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = new_branch_push(f"docs: quote\n\n```text\n{TRAILER}\n```")
    code, out, _ = run_event(capsys, tmp_path, "push", payload)
    assert (code, ":4:1: attribution-co-author-trailer" in out) == (1, True)


def test_a_session_link_line_is_a_hit_in_published_text(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    body = f"session-link: {PERMALINK}"
    payload = {"comment": {"body": body}}
    assert run_event(capsys, tmp_path, "pull_request_review_comment", payload)[0] == 1
    assert run_event(capsys, tmp_path, "push", new_branch_push(f"docs: x\n\n{body}"))[0] == 1


def test_a_missing_event_is_an_error_never_clean(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["github-event", "--event-name", "push", "--no-config"]) == 2
    assert "no event: pass --event-file or set GITHUB_EVENT_PATH" in capsys.readouterr().err
    missing = str(tmp_path / "does-not-exist.json")
    assert main(["github-event", "--event-file", missing, "--event-name", "push"]) == 2
    assert "cannot read the event file" in capsys.readouterr().err


# fences ---------------------------------------------------------------------------------


def numbers(text: str) -> list[int]:
    return [number for number, _ in unfenced_lines(text)]


def test_unfenced_lines_skip_a_closed_fence_of_backticks_or_tildes() -> None:
    assert numbers("a\n```\nb\n```\nc") == [1, 5]
    assert numbers("a\n~~~text\nb\n~~~\nc") == [1, 5]
    assert numbers("a\n````\nb\n```\nstill inside\n`````\nc") == [1, 7]


def test_a_fence_that_never_closes_exempts_nothing() -> None:
    assert numbers("a\n```\nb\nc") == [1, 2, 3, 4]
    assert numbers("a\n```\nb\n~~~\nc") == [1, 2, 3, 4, 5]
    assert numbers("a\n```\nb\n``` not a close\nc") == [1, 2, 3, 4, 5]


def test_a_backtick_fence_with_a_backtick_after_it_is_not_a_fence() -> None:
    assert numbers("``` a `b`\nc\n```\nd\n```") == [1, 2]


def test_a_fence_inside_a_block_quote_closes_inside_it() -> None:
    assert numbers("> quoted\n> ```\n> b\n> ```\nafter") == [1, 5]
    assert numbers("> > ```\n> > b\n> > ```") == []


def test_a_fence_whose_block_quote_ends_first_exempts_nothing() -> None:
    assert numbers("> ```\n> b\nafter\n```\nc\n```") == [1, 2, 3]


def test_a_fence_whose_list_item_ends_first_exempts_nothing() -> None:
    assert numbers("- item\n  ```\n  b\nafter\n  ```") == [1, 2, 3, 4, 5]
    assert numbers("- item\n  ```\n  b\n\n  ```\nafter") == [1, 6]


def test_findings_after_a_fence_keep_their_own_line_and_offset() -> None:
    text = f"intro\n```text\n{TRAILER}\n```\n\n{FOOTER}\n"
    findings = scan_surface(ATTRIBUTION, "pull_request.body", text)
    assert [(f.source, f.line, f.column) for f in findings] == [("pull_request.body", 6, 1)]
    assert text[findings[0].offset :].startswith(FOOTER)


def test_a_token_inside_a_closed_fence_is_still_reported_when_the_families_are_widened(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    body = f"logs:\n```text\ntoken = {FAKE_TOKEN}\n{TRAILER}\n```\n"
    payload = {"comment": {"body": body, "html_url": COMMENT_LINK}}
    assert run_event(capsys, tmp_path, "issue_comment", payload)[0] == 0
    code, out, err = run_event(
        capsys, tmp_path, "issue_comment", payload, "--families", "attribution,token"
    )
    assert code == 1
    assert "issue_comment.body:3:" in out
    assert "token-github-token" in out
    assert "attribution" not in out
    assert f"guardline: the text is at {COMMENT_LINK}\n" in err
    assert_absent(FAKE_TOKEN, out, err)


def test_text_over_the_size_limit_is_a_finding(tmp_path: Path) -> None:
    small = Scanner(families=("attribution",), max_text_chars=40)
    body = "```text\nquoted\n```\n" + "x" * 60
    findings = check_event(small, "issue_comment", {"comment": {"body": body}}, tmp_path).findings
    assert [f.rule_id for f in findings] == ["guardline-input-too-large"]


# a pull request ----------------------------------------------------------------------


def pull_request(base_id: str, head_id: str, **fields: Any) -> dict[str, Any]:
    return {
        "pull_request": {
            "title": "feat: notes",
            "body": "What changed.",
            "base": {"sha": base_id},
            "head": {"sha": head_id},
            **fields,
        }
    }


def test_a_clean_pull_request_passes(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = git(repo, "rev-parse", "HEAD")
    commit(repo, "feat: one\n")
    head = commit(repo, "feat: two\n")
    payload = pull_request(base, head, body=None)
    code, out, err = run_event(capsys, tmp_path, "pull_request", payload, repo=repo)
    assert (code, out) == (0, "")
    assert err == "guardline: 4 place(s) checked, 0 finding(s)\n"


def test_the_title_the_body_and_each_commit_message_are_named(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = git(repo, "rev-parse", "HEAD")
    bad = commit(repo, f"feat: one\n\n{TRAILER}\n")
    head = commit(repo, "feat: two\n")
    payload = pull_request(base, head, title=FOOTER, body=f"Notes.\n\n{FOOTER}\n")
    code, out, _ = run_event(
        capsys, tmp_path, "pull_request", payload, "--format", "json", repo=repo
    )
    document = json.loads(out)
    assert (code, document["blocked"], document["mode"]) == (1, True, "block")
    places = list(dict.fromkeys(f["source"] for f in document["findings"]))
    assert places == ["pull_request.title", "pull_request.body", f"commit {bad[:12]}"]


def test_a_scissors_line_in_one_commit_does_not_hide_another(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = git(repo, "rev-parse", "HEAD")
    hidden = commit(repo, f"fix: parser\n\n{TRAILER}\n")
    head = commit(repo, f"docs: notes\n\n{SCISSORS_LINE}\nbelow\n")
    payload = pull_request(base, head)
    code, out, _ = run_event(capsys, tmp_path, "pull_request", payload, repo=repo)
    assert (code, f"commit {hidden[:12]}:3:1:" in out) == (1, True)


def test_the_head_of_the_event_is_read_not_the_checkout(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = git(repo, "rev-parse", "HEAD")
    head = commit(repo, "feat: one\n")
    commit(repo, f"Merge the pull request\n\n{TRAILER}\n")
    payload = pull_request(base, head)
    assert run_event(capsys, tmp_path, "pull_request", payload, repo=repo)[0] == 0


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"base": {"sha": "1" * 40}}, "cannot resolve the base commit"),
        ({"head": {"sha": "1" * 40}}, "cannot resolve the head commit"),
        ({"base": {"sha": ZERO}}, "the event names no base commit"),
        ({"head": "main"}, "the event names no head commit"),
        ({"body": ["not", "text"]}, "pull_request.body is not text"),
    ],
)
def test_a_pull_request_that_cannot_be_judged_is_an_error(
    change: dict[str, Any],
    message: str,
    repo: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    head = git(repo, "rev-parse", "HEAD")
    payload = pull_request(head, head, **change)
    code, out, err = run_event(capsys, tmp_path, "pull_request", payload, repo=repo)
    assert (code, out) == (2, "")
    assert message in err


def test_an_event_without_its_object_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for name, key in (("pull_request", "pull_request"), ("issue_comment", "comment")):
        code, _, err = run_event(capsys, tmp_path, name, {key: "text"})
        assert code == 2
        assert f"the event has no {key} object" in err


# a push ------------------------------------------------------------------------------


def test_a_push_with_a_base_reads_every_message_from_git(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = git(repo, "rev-parse", "HEAD")
    bad = commit(repo, f"feat: one\n\n{TRAILER}\n")
    after = commit(repo, "feat: two\n")
    payload = {"before": before, "after": after, "commits": [], "forced": False}
    code, out, err = run_event(capsys, tmp_path, "push", payload, repo=repo)
    assert code == 1
    assert out.startswith(f"commit {bad[:12]}:3:1:")
    assert "guardline: 2 place(s) checked" in err


def test_a_push_whose_base_is_gone_is_an_error(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = {"before": "1" * 40, "after": git(repo, "rev-parse", "HEAD"), "commits": []}
    code, out, err = run_event(capsys, tmp_path, "push", payload, repo=repo)
    assert (code, out) == (2, "")
    assert "cannot resolve the base commit" in err


def test_a_forced_push_and_a_new_branch_read_the_commits_the_event_lists(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = new_branch_push("feat: one", f"feat: two\n\n{TRAILER}")
    payload["commits"].append({"id": "f" * 40, "message": TRAILER, "distinct": False})
    code, out, err = run_event(capsys, tmp_path, "push", payload)
    assert code == 1
    assert all(line.startswith(f"commit {'2' * 12}:3:") for line in out.splitlines())
    assert "guardline: 2 place(s) checked" in err
    forced = {**payload, "before": "3" * 40, "forced": True}
    assert run_event(capsys, tmp_path, "push", forced)[0] == 1


def test_a_push_that_deletes_a_branch_published_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = {"before": "1" * 40, "after": ZERO, "deleted": True, "commits": []}
    code, _, err = run_event(capsys, tmp_path, "push", payload)
    assert (code, err) == (0, "guardline: 0 place(s) checked, 0 finding(s)\n")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"after": ZERO}, "the event names no head commit"),
        ({"after": None}, "the event names no head commit"),
        ({"commits": None}, "the event has no commits list"),
        ({"commits": ["text"]}, "an entry of the commits list is not an object"),
        ({"commits": [{"id": "main", "message": "x"}]}, "has no commit id"),
        ({"commits": [{"id": "a" * 40, "message": None}]}, "has no message"),
    ],
)
def test_a_push_that_cannot_be_judged_is_an_error(
    change: dict[str, Any], message: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = {**new_branch_push("feat: one"), **change}
    code, out, err = run_event(capsys, tmp_path, "push", payload)
    assert (code, out) == (2, "")
    assert message in err


# comments, reviews and issues --------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "key", "place"),
    [
        ("issue_comment", "comment", "issue_comment.body"),
        ("pull_request_review_comment", "comment", "pull_request_review_comment.body"),
        ("pull_request_review", "review", "pull_request_review.body"),
        ("issues", "issue", "issue.body"),
    ],
)
def test_each_comment_like_event_is_judged_without_a_repository(
    name: str, key: str, place: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    nowhere = tmp_path / "no-repository"
    clean = {key: {"body": "Looks right.", "html_url": COMMENT_LINK}}
    assert run_event(capsys, tmp_path, name, clean, repo=nowhere)[0] == 0
    dirty = {key: {"body": f"Done.\n\n{FOOTER}", "html_url": COMMENT_LINK}}
    code, out, err = run_event(capsys, tmp_path, name, dirty, repo=nowhere)
    assert code == 1
    assert out.startswith(f"{place}:3:1: ")
    assert f"guardline: the text is at {COMMENT_LINK}\n" in err


def test_a_review_with_no_body_and_an_issue_title_are_handled(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_event(capsys, tmp_path, "pull_request_review", {"review": {"body": None}})[0] == 0
    payload = {"issue": {"title": FOOTER, "body": ""}}
    code, out, _ = run_event(capsys, tmp_path, "issues", payload)
    assert (code, out.startswith("issue.title:1:1: ")) == (1, True)


def test_a_link_that_is_not_a_plain_https_address_is_not_printed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for link in ("javascript:alert(1)", "https://example.com/a\n::error::x", 7):
        payload = {"comment": {"body": FOOTER, "html_url": link}}
        code, out, err = run_event(capsys, tmp_path, "issue_comment", payload)
        assert code == 1
        assert "the text is at" not in err
        assert "::error" not in out + err


# the event itself --------------------------------------------------------------------


def test_an_event_guardline_does_not_check_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("workflow_dispatch", "pull_request_target", ""):
        code, out, err = run_event(capsys, tmp_path, name or "x", {"comment": {"body": TRAILER}})
        assert (code, out) == (2, "")
        assert "this event is not one guardline checks" in err
    assert set(EVENTS) >= {"pull_request", "push", "issue_comment"}


@pytest.mark.parametrize("text", ["{ not json", "[1, 2]", '"text"', ""])
def test_an_event_file_that_is_not_a_json_object_is_an_error(
    text: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, err = run_event(capsys, tmp_path, "push", text)
    assert (code, out) == (2, "")
    assert "event file" in err


def test_read_event_refuses_a_directory_and_an_oversized_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(EventError, match="cannot read the event file: IsADirectoryError"):
        read_event(tmp_path)
    monkeypatch.setattr("guardline.github_event.MAX_EVENT_BYTES", 8)
    event = tmp_path / "event.json"
    event.write_text('{"before": "abc"}', encoding="utf-8")
    with pytest.raises(EventError, match="larger than 8 bytes"):
        read_event(event)


def test_the_event_and_its_name_come_from_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"comment": {"body": TRAILER}}), encoding="utf-8")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "issue_comment")
    assert main(["github-event", "--no-config"]) == 1
    assert "::error" not in capsys.readouterr().out
    assert main(["github-event", "--no-config", "--event-name", "deployment"]) == 2
    capsys.readouterr()


def test_a_run_inside_github_actions_adds_one_annotation_per_finding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    payload = {"comment": {"body": f"Done.\n\n{FOOTER}"}}
    code, out, _ = run_event(capsys, tmp_path, "issue_comment", payload)
    assert code == 1
    annotation = "::error title=guardline::issue_comment.body: "
    assert f"{annotation}attribution-generated-with-footer at line 3\n" in out
    code, out, _ = run_event(capsys, tmp_path, "issue_comment", payload, "--format", "json")
    assert (code, "::error" in out, json.loads(out)["blocked"]) == (1, False, True)


def test_event_base_prefers_the_pull_request_base() -> None:
    assert event_base({"pull_request": {"base": {"sha": "abc"}}, "before": "def"}) == "abc"
    assert event_base({"before": "def"}) == "def"
    assert event_base({"pull_request": {"base": "main"}, "before": 5}) is None
    assert event_base({}) is None


# families and configuration ----------------------------------------------------------


def test_only_the_attribution_family_runs_unless_the_families_are_widened(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = {"comment": {"body": f"token = {FAKE_TOKEN}"}}
    assert run_event(capsys, tmp_path, "issue_comment", payload)[0] == 0
    for families in ("token", "attribution, token", "all"):
        code, out, err = run_event(
            capsys, tmp_path, "issue_comment", payload, "--families", families
        )
        assert (code, "token-github-token" in out) == (1, True)
        assert_absent(FAKE_TOKEN, out, err)


@pytest.mark.parametrize(
    ("families", "message"),
    [
        (",", "--families must name at least one family, or all"),
        ("atribution", "unknown family(s): atribution"),
        ("env-dump", "no active rule judges text"),
    ],
)
def test_a_family_list_that_would_judge_nothing_is_an_error(
    families: str, message: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = {"comment": {"body": TRAILER}}
    code, out, err = run_event(capsys, tmp_path, "issue_comment", payload, "--families", families)
    assert (code, out) == (2, "")
    assert message in err


def test_the_configuration_of_the_repository_adds_rules_and_disables(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / "house.toml").write_text(
        'schema_version = 1\n\n[[rule]]\nid = "house-wip"\nfamily = "house"\n'
        'description = "A work in progress marker."\npattern = "WIP:"\n'
        'example_fires = "WIP: later"\nexample_clean = "done"\n',
        encoding="utf-8",
    )
    (repo / "guardline.toml").write_text(
        'mode = "report"\nrule_files = ["house.toml"]\n'
        'disable = ["attribution-generated-with-footer"]\n',
        encoding="utf-8",
    )
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"comment": {"body": f"WIP: later\n{FOOTER}"}}), "utf-8")
    argv = ["github-event", "--event-file", str(event), "--event-name", "issue_comment"]
    assert main([*argv, "--repo", str(repo)]) == 0
    capsys.readouterr()
    assert main([*argv, "--repo", str(repo), "--families", "attribution,house"]) == 1
    assert "issue_comment.body:1:1: house-wip [house]" in capsys.readouterr().out
    assert main([*argv, "--repo", str(repo), "--no-config"]) == 1
    capsys.readouterr()
    extra = ["--rules", str(repo / "house.toml"), "--families", "house", "--disable", "house-wip"]
    assert main([*argv, "--no-config", *extra]) == 2
    assert "unknown family(s): house" in capsys.readouterr().err
    assert main([*argv, "--config", str(repo / "guardline.toml"), "--families", "house"]) == 1
    capsys.readouterr()
