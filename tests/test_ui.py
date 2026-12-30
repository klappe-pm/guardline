"""The local settings page: who may use it, what it changes and what it never says."""

from __future__ import annotations

import http.client
import json
import re
import threading
import tomllib
from collections.abc import Iterator
from importlib import resources
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from guardline.ui import Page
from tests.helpers import assert_absent
from tests.samples import COMMIT_WITH_TRAILER, FAKE_TOKEN


class Browser:
    """A client that sends what a browser on this computer sends."""

    def __init__(self, page: Page) -> None:
        self.page = page
        self.cookie = ""

    def send(
        self, method: str, path: str, body: object = None, **headers: str
    ) -> tuple[int, dict[str, str], bytes]:
        connection = http.client.HTTPConnection("127.0.0.1", self.page.port, timeout=10)
        sent = {"Cookie": self.cookie}
        if method == "POST":
            sent["Content-Type"] = "application/json"
            sent["Origin"] = f"http://127.0.0.1:{self.page.port}"
        sent |= {name.replace("_", "-"): value for name, value in headers.items()}
        data = None if body is None else json.dumps(body)
        connection.request(method, path, body=data, headers=sent)
        answer = connection.getresponse()
        result = answer.status, dict(answer.getheaders()), answer.read()
        connection.close()
        return result

    def open(self) -> int:
        parts = urlsplit(self.page.address)
        status, headers, _ = self.send("GET", f"{parts.path}?{parts.query}")
        self.cookie = headers.get("Set-Cookie", "").split(";")[0]
        return status

    def state(self) -> dict[str, object]:
        status, _, body = self.send("GET", "/api/state")
        assert status == 200, body
        value = json.loads(body)
        assert isinstance(value, dict)
        return value

    def save(self, **changes: object) -> tuple[int, dict[str, object]]:
        state = self.state()
        body = {
            "revision": state["revision"],
            "mode": state["mode"],
            "families": [item["name"] for item in state["families"] if item["on"]],  # type: ignore[attr-defined]
            "disable": [item["id"] for item in state["rules"] if not item["on"]],  # type: ignore[attr-defined]
            "exclude": state["exclude"],
        }
        status, _, answer = self.send("POST", "/api/save", body | changes)
        return status, json.loads(answer)


@pytest.fixture
def browser(tmp_path: Path) -> Iterator[Browser]:
    (tmp_path / ".git").mkdir()
    page = Page(tmp_path)
    thread = threading.Thread(target=page.serve, daemon=True)
    thread.start()
    yield Browser(page)
    page.stop()
    thread.join(10)
    assert not thread.is_alive()


def test_the_key_works_once_and_nothing_answers_without_it(browser: Browser) -> None:
    for path in ("/", "/api/state", "/app.js", "/start?key=wrong", "/start"):
        assert browser.send("GET", path)[0] == 403
    assert browser.send("POST", "/api/save", {})[0] == 403
    first = urlsplit(browser.page.address)
    assert browser.open() == 303
    assert browser.send("GET", "/")[0] == 200
    assert Browser(browser.page).send("GET", f"/start?{first.query}")[0] == 403


def test_another_site_or_host_name_is_refused(browser: Browser) -> None:
    browser.open()
    assert browser.send("GET", "/api/state", Host="evil.example")[0] == 421
    assert browser.send("POST", "/api/save", {}, Origin="http://evil.example")[0] == 403
    assert browser.send("POST", "/api/save", {}, Content_Type="text/plain")[0] == 415
    assert browser.send("GET", "/../ui.py")[0] == 404
    assert browser.send("POST", "/api/none", {})[0] == 404


def test_every_answer_carries_the_security_headers(browser: Browser) -> None:
    browser.open()
    for path in ("/", "/api/state", "/none"):
        headers = browser.send("GET", path)[1]
        assert "default-src 'none'" in headers["Content-Security-Policy"]
        assert "unsafe" not in headers["Content-Security-Policy"]
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert headers["Cache-Control"] == "no-store"


def test_saving_writes_the_file_and_nothing_else(browser: Browser) -> None:
    browser.open()
    file = browser.page.folder / "guardline.toml"
    assert not file.exists()
    status, state = browser.save(
        mode="report", disable=["attribution-robot-byline"], exclude=["*.lock"]
    )
    assert status == 200
    assert state["exists"] is True
    assert tomllib.loads(file.read_text(encoding="utf-8")) == {
        "mode": "report",
        "disable": ["attribution-robot-byline"],
        "exclude": ["*.lock"],
    }


@pytest.mark.parametrize(
    ("families", "expected"),
    [
        (["attribution", "env-dump", "token"], {}),
        (["token"], {"families": ["token"]}),
        (["token", "house"], {"families": ["token"], "optional_families": ["house"]}),
        (["house"], {"families": ["house"], "optional_families": ["house"]}),
    ],
)
def test_families_round_trip(
    browser: Browser, families: list[str], expected: dict[str, object]
) -> None:
    browser.open()
    status, state = browser.save(families=families)
    assert status == 200, state
    assert {item["name"] for item in state["families"] if item["on"]} == set(families)  # type: ignore[attr-defined]
    text = (browser.page.folder / "guardline.toml").read_text(encoding="utf-8")
    assert tomllib.loads(text) == {"mode": "block", **expected}


def test_turning_a_family_off_drops_its_disabled_rules(browser: Browser) -> None:
    browser.open()
    state = browser.state()
    rule = next(item["id"] for item in state["rules"] if item["family"] == "house")  # type: ignore[attr-defined]
    everything = ["attribution", "env-dump", "token"]
    assert browser.save(families=[*everything, "house"], disable=[rule])[0] == 200
    status, state = browser.save(families=everything)
    assert status == 200, state


@pytest.mark.parametrize(
    "changes",
    [
        {"mode": "loud"},
        {"families": []},
        {"families": ["tokn"]},
        {"disable": ["no-such-rule"]},
        {"exclude": "all"},
        {"exclude": [1]},
    ],
)
def test_a_bad_save_is_refused_and_writes_nothing(
    browser: Browser, changes: dict[str, object]
) -> None:
    browser.open()
    status, answer = browser.save(**changes)
    assert status == 400
    assert answer["error"]
    assert not (browser.page.folder / "guardline.toml").exists()


def test_a_file_changed_meanwhile_is_not_overwritten(browser: Browser) -> None:
    browser.open()
    revision = browser.state()["revision"]
    file = browser.page.folder / "guardline.toml"
    file.write_text('mode = "report"\n', encoding="utf-8")
    assert browser.save(revision=revision, mode="block")[0] == 409
    assert file.read_text(encoding="utf-8") == 'mode = "report"\n'


def test_trying_text_names_the_rule_and_never_the_value(browser: Browser) -> None:
    browser.open()
    status, _, body = browser.send("POST", "/api/try", {"text": f"T={FAKE_TOKEN}", "kind": "text"})
    assert status == 200
    assert json.loads(body)["findings"]
    assert_absent(FAKE_TOKEN, body.decode())
    status, _, body = browser.send("POST", "/api/try", {"text": "printenv", "kind": "command"})
    assert json.loads(body)["findings"]
    assert browser.send("POST", "/api/try", {"text": 5, "kind": "text"})[0] == 400


def test_checking_the_project_counts_what_it_read(browser: Browser) -> None:
    browser.open()
    folder = browser.page.folder
    (folder / "bad.txt").write_text(COMMIT_WITH_TRAILER, encoding="utf-8")
    (folder / "skip.lock").write_text(COMMIT_WITH_TRAILER, encoding="utf-8")
    (folder / "link").symlink_to(folder / "bad.txt")
    assert browser.save(exclude=["*.lock", "guardline.toml"])[0] == 200
    answer = json.loads(browser.send("POST", "/api/check", {})[2])
    assert (answer["checked"], answer["unread"], answer["complete"]) == (1, 1, True)
    assert {item["source"] for item in answer["findings"]} == {"bad.txt"}


def test_the_page_stops_when_nothing_uses_it(tmp_path: Path) -> None:
    page = Page(tmp_path)
    thread = threading.Thread(target=page.serve, args=(0.1,), daemon=True)
    thread.start()
    thread.join(10)
    assert not thread.is_alive()


def test_the_page_files_keep_the_house_design_rules() -> None:
    folder = resources.files("guardline").joinpath("data", "ui")
    text = {
        name: folder.joinpath(name).read_text("utf-8")
        for name in ("index.html", "app.css", "app.js", "tokens.css")
    }
    for name in ("index.html", "app.css", "app.js"):
        assert not re.search(
            r"#[0-9a-fA-F]{3,8}\b(?=[;\s\"'])", text[name].replace('href="#', "")
        ), name
    assert "innerHTML" not in text["app.js"]
    assert not re.search(r"\bInter\b", "".join(text.values()))
    assert "http" not in text["index.html"] + text["app.css"] + text["app.js"]
