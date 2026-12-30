"""The local settings page: ``guardline ui``.

A small web server for one person on one computer. It listens on 127.0.0.1 only and stops
when it is idle. The address it prints carries a key that works once and becomes a
session cookie, so another program or a web page cannot use the server. It never prints,
stores or sends the text it checks: an answer names rules and positions only.
"""

from __future__ import annotations

import fnmatch
import hmac
import json
import os
import secrets
import subprocess
import threading
import time
import webbrowser
from collections.abc import Mapping, Sequence
from dataclasses import replace
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from typing import IO, Any
from urllib.parse import parse_qs, urlsplit

from guardline import __version__
from guardline._request_guards import check_request, read_json, security_headers
from guardline.config import MODES, build_ruleset, build_scanner
from guardline.engine import Scanner
from guardline.errors import ConfigError, GuardlineError
from guardline.initcmd import (
    claude_code_snippet,
    hook_command,
    pre_commit_snippet,
    write_plan,
)
from guardline.model import Finding
from guardline.optional import OPTIONAL_FAMILIES, optional_rules
from guardline.settings import Settings, load_settings, plan_change

HOST = "127.0.0.1"
IDLE_SECONDS = 30 * 60
MAX_BODY_BYTES = 2 * 1024 * 1024
MAX_CHECK_FILES = 5000
MAX_CHECK_SECONDS = 30.0
MAX_SHOWN_FINDINGS = 300
SKIP_FOLDERS = frozenset({".git", "node_modules", ".venv", "venv", "__pycache__"})
"""Folders a project check does not enter when the project is not a git repository."""

MODE_WORDS = {
    "block": "Stops the action when a rule finds something.",
    "report": "Lists what the rules find and lets the action go ahead.",
}
FAMILY_WORDS = {
    "attribution": "Text that credits an AI tool, such as a co-author line in a commit.",
    "env-dump": "Commands that print this computer's stored settings and passwords.",
    "token": "Passwords, keys and tokens written into text.",
    "house": "Long dashes, co-author lines from anyone, and other house style rules.",
    "private-names": "Home folder paths, and your own list of private words if you name one.",
}
"""What the page says about each choice, for a person who does not write code."""
FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/tokens.css": ("tokens.css", "text/css; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}
CONTENT_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src data:; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


class Changed(GuardlineError):
    """The file changed after the page read it."""


def _strings(body: Mapping[str, Any], key: str) -> list[str]:
    value = body.get(key)
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise ConfigError(f"{key} must be a list of text")
    return list(dict.fromkeys(value))


def describe(settings: Settings) -> dict[str, object]:
    """Return everything the page shows about a configuration."""
    config = settings.config()
    rules = build_ruleset(replace(config, disable=()))
    present = list(dict.fromkeys(rule.family for rule in rules))
    standard = [name for name in present if name not in OPTIONAL_FAMILIES]
    chosen = set(standard if config.families is None else config.families)
    chosen |= set(config.optional_families)
    packaged = [rule for name in OPTIONAL_FAMILIES for rule in optional_rules(name)]
    every = {rule.id: rule for rule in (*rules, *packaged)}.values()
    mode = config.mode or "block"
    command, found = hook_command(settings.path)
    return {
        "version": __version__,
        "path": str(settings.path),
        "exists": settings.text is not None,
        "revision": settings.revision,
        "mode": mode,
        "modes": [{"name": name, "help": MODE_WORDS[name]} for name in reversed(MODES)],
        "families": [
            {
                "name": name,
                "optional": name in OPTIONAL_FAMILIES,
                "on": name in chosen,
                "rules": sum(1 for rule in every if rule.family == name),
                "help": FAMILY_WORDS.get(name, "Rules from a rule file of this project."),
            }
            for name in (*standard, *OPTIONAL_FAMILIES)
        ],
        "rules": [
            {
                "id": rule.id,
                "family": rule.family,
                "description": rule.description,
                "on": rule.id not in config.disable,
            }
            for rule in every
        ],
        "exclude": list(config.exclude),
        "claude_code": claude_code_snippet(command),
        "command_found": found,
        "pre_commit": pre_commit_snippet(mode),
    }


def apply_changes(settings: Settings, body: Mapping[str, Any]) -> None:
    """Write the settings the page sent.

    Raises:
        Changed: the file is not the one the page read.
        ConfigError: a value is invalid. Nothing is written.
    """
    if body.get("revision") != settings.revision:
        raise Changed("The settings file changed since this page read it. Load the page again.")
    config = settings.config()
    on = _strings(body, "families")
    standard = {
        rule.family
        for rule in build_ruleset(replace(config, disable=()))
        if rule.family not in OPTIONAL_FAMILIES
    }
    unknown = sorted(set(on) - standard - set(OPTIONAL_FAMILIES))
    if unknown:
        raise ConfigError(f"unknown family: {', '.join(unknown)}")
    if not on:
        raise ConfigError("Turn on at least one rule family.")
    optional = [name for name in OPTIONAL_FAMILIES if name in on]
    chosen = sorted(standard & set(on))
    # A rule of a family that is now off is not loaded, so its id cannot stay in the list.
    gone = {
        rule.id for name in OPTIONAL_FAMILIES if name not in on for rule in optional_rules(name)
    }
    if body.get("mode") not in MODES:
        raise ConfigError(f"mode must be one of: {', '.join(MODES)}")
    changes: dict[str, object] = {
        "mode": body["mode"],
        # With every standard family on, the key is left out, so a family that a later
        # release adds is on too. With none on, the optional families stand alone.
        "families": None if set(chosen) == standard else chosen or optional,
        "optional_families": optional,
        "disable": [item for item in _strings(body, "disable") if item not in gone],
        "exclude": _strings(body, "exclude"),
    }
    plan = plan_change(settings, changes)
    if plan.new != (plan.old or ""):
        write_plan(plan)


def project_files(folder: Path) -> list[Path]:
    """List a project's files: what git tracks or would add, else every file but the usual
    installed and cached folders."""
    try:
        listed = subprocess.run(  # noqa: S603 (fixed argument list, no shell)
            ["git", "-C", str(folder), "ls-files", "-z", "-c", "-o", "--exclude-standard"],  # noqa: S607
            capture_output=True,
            check=True,
            timeout=MAX_CHECK_SECONDS,
        ).stdout
        return sorted({folder / os.fsdecode(name) for name in listed.split(b"\0") if name})
    except (OSError, subprocess.SubprocessError):
        pass
    found: list[Path] = []
    for current, folders, files in os.walk(folder):
        folders[:] = sorted(name for name in folders if name not in SKIP_FOLDERS)
        found.extend(Path(current) / name for name in sorted(files))
        if len(found) > MAX_CHECK_FILES:
            break
    return found


def check_project(scanner: Scanner, folder: Path, exclude: Sequence[str]) -> dict[str, object]:
    """Scan a project's files and say how many were read, so a partial check never looks whole."""
    findings: list[Finding] = []
    checked = unread = 0
    complete = True
    stop = time.monotonic() + MAX_CHECK_SECONDS
    for path in project_files(folder):
        name = path.relative_to(folder).as_posix()
        if any(fnmatch.fnmatch(name, p) or fnmatch.fnmatch(path.name, p) for p in exclude):
            continue
        if checked >= MAX_CHECK_FILES or time.monotonic() > stop:
            complete = False
            break
        if path.is_symlink() or not path.is_file():
            unread += 1
            continue
        try:
            with path.open("rb") as handle:
                data = handle.read(scanner.max_text_chars + 1)
        except OSError:
            unread += 1
            continue
        checked += 1
        if len(data) > scanner.max_text_chars:
            findings.append(scanner.oversize_finding(name))
        else:
            findings.extend(scanner.scan_text(data.decode("utf-8", errors="replace"), name))
    return {
        "checked": checked,
        "unread": unread,
        "complete": complete,
        "total": len(findings),
        "findings": [finding.to_dict() for finding in findings[:MAX_SHOWN_FINDINGS]],
    }


class Page:
    """What one run of the local page holds: the project, the keys and the server."""

    def __init__(self, folder: Path, config: Path | None = None, port: int = 0) -> None:
        self.folder = folder.resolve()
        self.config = config
        self.key: str | None = secrets.token_urlsafe(32)
        self.session = secrets.token_urlsafe(32)
        self.lock = threading.Lock()
        self.used = time.monotonic()
        load_settings(self.folder, self.config).config()
        page = self

        class Bound(Handler):
            pass

        Bound.page = page
        self.server = ThreadingHTTPServer((HOST, port), Bound)
        self.server.daemon_threads = True
        self.port = int(self.server.server_address[1])

    @property
    def cookie(self) -> str:
        """The cookie name. Cookies are shared between ports, so it names the port."""
        return f"guardline_{self.port}"

    @property
    def address(self) -> str:
        """The address that opens the page. Its key works once."""
        return f"http://{HOST}:{self.port}/start?key={self.key}"

    def settings(self) -> Settings:
        """Read the configuration again, so the page never shows an old one."""
        return load_settings(self.folder, self.config)

    def open_session(self, given: str) -> bool:
        """Accept the key of the address once."""
        with self.lock:
            if self.key is None or not hmac.compare_digest(given.encode(), self.key.encode()):
                return False
            self.key = None
            return True

    def answer(self, path: str, body: Mapping[str, Any]) -> dict[str, object]:
        """Do one action of the page.

        Raises:
            GuardlineError: the action cannot be done; the message is for the person.
            KeyError: there is no such action.
        """
        settings = self.settings()
        if path == "/api/save":
            with self.lock:
                apply_changes(self.settings(), body)
            return describe(self.settings())
        if path == "/api/try":
            text, kind = body.get("text"), body.get("kind")
            if not isinstance(text, str) or kind not in ("text", "command"):
                raise ConfigError("Type some text to check.")
            scanner = build_scanner(settings.config())
            found = scanner.scan_command(text) if kind == "command" else scanner.scan_text(text)
            return {"findings": [finding.to_dict() for finding in found[:MAX_SHOWN_FINDINGS]]}
        if path == "/api/check":
            config = settings.config()
            scanner = build_scanner(config)
            if not any(rule.scope == "text" for rule in scanner.rules):
                raise ConfigError(
                    "No rule that is on judges file text. Turn on the attribution or token family."
                )
            return check_project(scanner, self.folder, config.exclude)
        raise KeyError(path)

    def stop(self) -> None:
        """Stop the server from another thread."""
        threading.Thread(target=self.server.shutdown, daemon=True).start()

    def serve(self, idle: float = IDLE_SECONDS) -> None:
        """Answer until the page is stopped or nothing has used it for ``idle`` seconds."""

        def watch() -> None:
            while time.monotonic() - self.used < idle:
                time.sleep(min(idle / 4, 5.0))
            self.server.shutdown()

        threading.Thread(target=watch, daemon=True).start()
        try:
            self.server.serve_forever(poll_interval=0.2)
        finally:
            self.server.server_close()


class Handler(BaseHTTPRequestHandler):
    """Answers one request, after the request guards and the session check."""

    page: Page
    timeout = 10
    server_version = "guardline"
    sys_version = ""

    def log_message(self, format: str, *args: object) -> None:
        """Log nothing: a request line can hold the key."""

    def _send(
        self, status: int, data: bytes, kind: str, extra: Mapping[str, str] | None = None
    ) -> None:
        self.send_response(status)
        headers = {
            **security_headers(referrer_policy="no-referrer"),
            "Content-Security-Policy": CONTENT_POLICY,
            "Cache-Control": "no-store",
            "Content-Type": kind,
            "Content-Length": str(len(data)),
            "Connection": "close",
            **(extra or {}),
        }
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def _json(self, status: int, value: Mapping[str, object]) -> None:
        self._send(status, json.dumps(value).encode("utf-8"), "application/json; charset=utf-8")

    def _refused(self) -> bool:
        decision = check_request(
            self.command, self.headers, self.client_address, port=self.page.port
        )
        if not decision.ok:
            self._json(decision.status or 403, {"error": decision.reason or "refused"})
        return not decision.ok

    def _signed_in(self) -> bool:
        try:
            held = SimpleCookie(self.headers.get("Cookie", "")).get(self.page.cookie)
        except CookieError:
            return False
        return held is not None and hmac.compare_digest(
            held.value.encode(), self.page.session.encode()
        )

    def _no_session(self) -> None:
        message = "This page needs the address that guardline ui printed. Run guardline ui again."
        self._send(403, message.encode(), "text/plain; charset=utf-8")

    def do_GET(self) -> None:
        """Serve the page, its files and the current settings."""
        if self._refused():
            return
        parts = urlsplit(self.path)
        if parts.path == "/start":
            given = parse_qs(parts.query).get("key", [""])[0]
            if self._signed_in() or self.page.open_session(given):
                held = f"{self.page.cookie}={self.page.session}; HttpOnly; SameSite=Strict; Path=/"
                self._send(303, b"", "text/plain", {"Location": "/", "Set-Cookie": held})
            else:
                self._no_session()
            return
        if not self._signed_in():
            self._no_session()
            return
        self.page.used = time.monotonic()
        if parts.path == "/api/state":
            self._act(lambda: describe(self.page.settings()))
        elif parts.path in FILES:
            name, kind = FILES[parts.path]
            entry = resources.files("guardline").joinpath("data", "ui", name)
            self._send(200, entry.read_bytes(), kind)
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        """Do one action. The guards have already refused another site's page."""
        if self._refused():
            return
        if not self._signed_in():
            self._no_session()
            return
        read = read_json(self.rfile, self.headers, max_bytes=MAX_BODY_BYTES)
        if not read.ok:
            self._json(read.status or 400, {"error": read.reason or "refused"})
            return
        self.page.used = time.monotonic()
        if self.path == "/api/stop":
            self._json(200, {"stopped": True})
            self.page.stop()
            return
        self._act(lambda: self.page.answer(self.path, read.value))

    def _act(self, action: Any) -> None:
        try:
            self._json(200, action())
        except Changed as error:
            self._json(409, {"error": str(error)})
        except GuardlineError as error:
            self._json(400, {"error": str(error)})
        except KeyError:
            self._json(404, {"error": "not found"})
        except Exception as error:
            self._json(500, {"error": f"internal error ({error.__class__.__name__})"})


def run_ui(
    out: IO[str], folder: Path, config: Path | None = None, *, port: int = 0, browser: bool = True
) -> int:
    """Run the local page until it is stopped. Returns the exit code.

    Raises:
        ConfigError: the configuration cannot be read, or the port is taken.
    """
    if not folder.is_dir():
        raise ConfigError(f"{folder} is not a folder")
    try:
        page = Page(folder, config, port)
    except (OSError, OverflowError):
        raise ConfigError(f"cannot listen on port {port}; choose another --port") from None
    out.write(f"Guardline settings: {page.address}\n")
    out.write("The address works once, on this computer only. Press Control-C to stop.\n")
    out.flush()
    if browser:
        webbrowser.open(page.address)
    try:
        page.serve()
    except KeyboardInterrupt:
        out.write("\n")
    out.write("Stopped.\n")
    return 0
