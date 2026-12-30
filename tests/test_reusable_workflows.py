"""The two reusable workflows: pinned actions, least permissions and a pinned release."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from tests.conftest import ROOT

pytestmark = pytest.mark.repo_only

WORKFLOWS = ROOT / ".github" / "workflows"
EVENT = WORKFLOWS / "github-event.yml"
COMMENT = WORKFLOWS / "github-event-comment.yml"
BOTH = pytest.mark.parametrize("path", [EVENT, COMMENT], ids=lambda p: p.name)
GUIDE = ROOT / "docs" / "how-to-guides" / "check-github-events.md"


def body(path: Path) -> str:
    """The workflow without its comment lines, so prose cannot satisfy or break a check."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return "\n".join(line for line in lines if not line.lstrip().startswith("#")) + "\n"


def script_lines(text: str) -> list[str]:
    """The lines of every ``run:`` script: the ones a shell executes."""
    found: list[str] = []
    indent: int | None = None
    for line in text.splitlines():
        depth = len(line) - len(line.lstrip())
        if indent is not None and line.strip() and depth > indent:
            found.append(line.strip())
            continue
        indent = None
        match = re.match(r"\s*(?:- )?run:\s*(.*)$", line)
        if match:
            if match.group(1) in ("|", ""):
                indent = depth
            else:
                found.append(match.group(1))
    return found


@BOTH
def test_the_workflow_is_only_ever_called(path: Path) -> None:
    text = body(path)
    triggers = text.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert re.findall(r"^  (\w+):", triggers, re.MULTILINE) == ["workflow_call"]
    assert re.findall(r"^      ([\w-]+):$", triggers, re.MULTILINE) == [
        "guardline-version",
        "families",
        "python-version",
    ]
    assert "guardline-version:\n        description:" in triggers
    assert re.search(r"guardline-version:\n(?:        .*\n)*?        required: true\n", triggers)


@BOTH
def test_every_action_is_pinned_to_a_full_commit_with_a_version_comment(path: Path) -> None:
    text = body(path)
    uses = re.findall(r"uses:\s*(\S+)", text)
    assert uses
    for ref in uses:
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", ref), ref
    for line in text.splitlines():
        if "uses:" in line:
            assert re.search(r"# v\d+\.\d+\.\d+$", line), f"no version comment: {line.strip()}"


def test_the_actions_are_the_ones_the_ci_workflow_pins() -> None:
    ci = set(re.findall(r"uses:\s*(\S+)", (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")))
    for path in (EVENT, COMMENT):
        assert set(re.findall(r"uses:\s*(\S+)", body(path))) <= ci, path.name


@BOTH
def test_the_workflow_grants_nothing_by_default(path: Path) -> None:
    text = body(path)
    assert re.search(r"^permissions: \{\}$", text, re.MULTILINE)
    assert "write" not in text
    assert "id-token" not in text
    assert "secrets" not in text
    assert "pull_request_target" not in text
    assert "timeout-minutes:" in text


def test_the_event_check_reads_the_repository_and_nothing_else() -> None:
    text = body(EVENT)
    assert re.findall(r"^    permissions:\n((?:      .*\n)+)", text, re.MULTILINE) == [
        "      contents: read\n"
    ]
    assert text.count("actions/checkout") == 1
    assert text.count("persist-credentials: false") == 1
    assert "fetch-depth: 0" in text
    assert "guardline github-event --no-config" in text


def test_the_comment_check_has_no_permission_and_no_checkout() -> None:
    text = body(COMMENT)
    assert text.count("permissions: {}") == 2
    assert "actions/checkout" not in text
    assert "contents:" not in text
    assert "guardline github-event --no-config" in text


@BOTH
def test_guardline_is_installed_by_release_number_only(path: Path) -> None:
    text = body(path)
    installs = [line for line in script_lines(text) if "pip install" in line]
    assert installs == ['python -m pip install --no-deps "guardline==$GUARDLINE_VERSION"']
    assert "GUARDLINE_VERSION: ${{ inputs.guardline-version }}" in text
    assert "git+" not in text
    assert not re.search(r"@(main|master|latest|v\d+)\b", text)


@BOTH
def test_no_expression_is_written_into_a_script(path: Path) -> None:
    text = body(path)
    assert script_lines(text)
    for line in script_lines(text):
        assert "${{" not in line, line
    for line in text.splitlines():
        if "${{" in line:
            assert re.fullmatch(r"\s+[\w-]+: \$\{\{ inputs\.[\w-]+ \}\}", line), line


def version_guard(path: Path) -> str:
    """The shell ``case`` that judges the version input, as one script."""
    lines = script_lines(body(path))
    start = lines.index('case "$GUARDLINE_VERSION" in')
    end = lines.index("esac", start)
    return "\n".join(lines[start : end + 1])


@BOTH
@pytest.mark.parametrize(
    ("version", "accepted"),
    [
        ("1.2.3", True),
        ("10.0.12", True),
        ("", False),
        ("main", False),
        ("1.2.3 --index-url=https://example.com", False),
        ("1.2.*", False),
        (">=1", False),
        (".1", False),
        ("1.", False),
        ("1..2", False),
        ("1.2.3\n9", False),
    ],
)
def test_the_version_input_must_be_a_release_number(
    path: Path, version: str, accepted: bool
) -> None:
    done = subprocess.run(  # noqa: S603 (fixed argument list)
        ["sh", "-c", version_guard(path)],  # noqa: S607
        env={"GUARDLINE_VERSION": version, "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert (done.returncode == 0) is accepted, done.stderr


@pytest.mark.parametrize(
    ("path", "events"),
    [
        (EVENT, {"pull_request", "push"}),
        (
            COMMENT,
            {"issue_comment", "pull_request_review_comment", "pull_request_review", "issues"},
        ),
    ],
    ids=["github-event.yml", "github-event-comment.yml"],
)
def test_each_workflow_refuses_the_events_of_the_other(path: Path, events: set[str]) -> None:
    lines = script_lines(body(path))
    start = lines.index('case "$GITHUB_EVENT_NAME" in')
    guard = "\n".join(lines[start : lines.index("esac", start) + 1])
    every = {"pull_request", "push", "issue_comment", "pull_request_review_comment"}
    every |= {"pull_request_review", "issues", "workflow_dispatch", "pull_request_target"}
    for name in sorted(every):
        done = subprocess.run(  # noqa: S603 (fixed argument list)
            ["sh", "-c", guard],  # noqa: S607
            env={"GITHUB_EVENT_NAME": name, "PATH": "/usr/bin:/bin"},
            capture_output=True,
            check=False,
        )
        assert (done.returncode == 0) is (name in events), name


def test_the_guide_shows_a_caller_for_each_workflow() -> None:
    text = GUIDE.read_text(encoding="utf-8")
    callers = re.findall(r"```yaml\n(.*?)```", text, re.DOTALL)
    assert len(callers) == 2
    for caller, name in zip(callers, ("github-event.yml", "github-event-comment.yml"), strict=True):
        assert f"uses: klappe-pm/guardline/.github/workflows/{name}@" in caller
        assert "guardline-version:" in caller
        assert "permissions:" in caller
        assert len(caller.splitlines()) <= 16
        assert not re.search(r"@(main|master|latest)\b", caller)
    assert "pull_request:" in callers[0] and "push:" in callers[0]
    assert "issue_comment:" in callers[1]
    assert "issue_comment" not in callers[0]
