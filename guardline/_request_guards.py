"""Request Guards 0.1.0: the checks a small server makes before it acts on a request. Standard library only.

Every check returns a Decision: ok, or a status and a short reason. A wrong option raises a
TypeError or a ValueError. The full behavior is in the README of the request-guards shared component.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional, Sequence, Union

__version__ = "0.1.0"

_STATUS = {
    "not-loopback": 403,
    "host": 421,
    "cross-site": 403,
    "origin": 403,
    "too-large": 413,
    "not-json": 415,
    "bad-json": 400,
    "bad-length": 400,
}
_LOOPBACK_ADDRESSES = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1"})
_LOOPBACK_NAMES = ("127.0.0.1", "localhost", "[::1]")
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_HOST = r"(?:[a-z0-9.-]+|\[[0-9a-f:.]+\])(?::[0-9]{1,5})?"
_HOST_SHAPE = re.compile(_HOST)
_ORIGIN_SHAPE = re.compile(r"https?://" + _HOST)
_REFERRER_POLICIES = (
    "no-referrer",
    "no-referrer-when-downgrade",
    "origin",
    "origin-when-cross-origin",
    "same-origin",
    "strict-origin",
    "strict-origin-when-cross-origin",
)
# Lower case for A to Z only, so no other character can turn into an ASCII letter.
_LOWER = {code: code + 32 for code in range(65, 91)}
_LINE_LIMIT = 1024
_TRAILER_LINES = 32


@dataclass(frozen=True)
class Decision:
    """The answer of a check. A read adds `body`, and a JSON read adds `value`."""

    ok: bool
    status: Optional[int] = None
    reason: Optional[str] = None
    body: Optional[bytes] = None
    value: Any = None


_OK = Decision(True)


def _refuse(reason: str) -> Decision:
    return Decision(False, _STATUS[reason], reason)


def _lower(text: str) -> str:
    return text.translate(_LOWER)


def _header(headers: Any, name: str) -> Optional[str]:
    """One header by name, whatever the case of the name. A name given twice is joined, so it matches nothing."""
    if hasattr(headers, "get_all"):
        found = [str(value) for value in headers.get_all(name) or []]
    elif isinstance(headers, Mapping):
        found = []
        for key, value in headers.items():
            if not isinstance(key, str) or _lower(key) != name or value is None:
                continue
            found.extend(str(one) for one in (value if isinstance(value, (list, tuple)) else [value]))
    else:
        raise TypeError("headers must be a mapping or an http.server headers object")
    return ", ".join(found) if found else None


def _host_set(port: Optional[int], allowed_hosts: Iterable[str]) -> frozenset[str]:
    if port is not None and (isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535):
        raise ValueError("port must be a whole number from 1 to 65535")
    if isinstance(allowed_hosts, (str, bytes)):
        raise TypeError("allowed_hosts must be a list of names, not one text")
    hosts = set() if port is None else {f"{name}:{port}" for name in _LOOPBACK_NAMES}
    for host in allowed_hosts:
        if not isinstance(host, str) or not _HOST_SHAPE.fullmatch(_lower(host)):
            raise ValueError('allowed_hosts takes names such as "example.com" or "example.com:8443", with no scheme and no path')
        hosts.add(_lower(host))
    if not hosts:
        raise ValueError("give port, allowed_hosts or both, or no Host can pass")
    return frozenset(hosts)


def _origin_list(expected_origin: Union[str, Sequence[str]]) -> list[str]:
    origins = [expected_origin] if isinstance(expected_origin, str) else list(expected_origin)
    if not origins:
        raise ValueError("expected_origin is empty")
    for origin in origins:
        if not isinstance(origin, str) or not _ORIGIN_SHAPE.fullmatch(_lower(origin)):
            raise ValueError('expected_origin takes origins such as "https://example.com", with no path and no final slash')
    return [_lower(origin) for origin in origins]


def _missing_choice(missing_origin: str) -> str:
    if missing_origin not in ("refuse", "allow"):
        raise ValueError("missing_origin must be 'refuse' or 'allow'")
    return missing_origin


def _method(method: Any) -> str:
    if not isinstance(method, str) or not method:
        raise TypeError("method must be text")
    return method


def check_loopback(address: Any) -> Decision:
    """Check 1. The caller is on this machine. Give it the address of the socket, never a forwarded header."""
    if isinstance(address, (tuple, list)) and address:
        address = address[0]
    return _OK if isinstance(address, str) and address in _LOOPBACK_ADDRESSES else _refuse("not-loopback")


def check_host(host: Optional[str], *, port: Optional[int] = None, allowed_hosts: Iterable[str] = ()) -> Decision:
    """Check 2. The Host header names this server. With `port`, the three loopback names on that port pass."""
    hosts = _host_set(port, allowed_hosts)
    return _OK if isinstance(host, str) and _lower(host) in hosts else _refuse("host")


def check_same_origin_write(
    method: str,
    *,
    origin: Optional[str],
    sec_fetch_site: Optional[str],
    expected_origin: Union[str, Sequence[str]],
    missing_origin: str = "refuse",
) -> Decision:
    """Check 3. A write comes from this server's own pages. GET, HEAD and OPTIONS always pass."""
    _method(method)
    expected = _origin_list(expected_origin)
    _missing_choice(missing_origin)
    if method in _SAFE_METHODS:
        return _OK
    if sec_fetch_site is not None and _lower(str(sec_fetch_site)) not in ("same-origin", "none"):
        return _refuse("cross-site")
    if origin is None:
        return _OK if missing_origin == "allow" else _refuse("origin")
    return _OK if _lower(str(origin)) in expected else _refuse("origin")


def check_request(
    method: str,
    headers: Any,
    client_address: Any = None,
    *,
    port: Optional[int] = None,
    allowed_hosts: Iterable[str] = (),
    expected_origin: Union[str, Sequence[str], None] = None,
    scheme: str = "http",
    missing_origin: str = "refuse",
    loopback_only: bool = True,
) -> Decision:
    """Checks 1 to 3 in order. In an http.server handler: self.command, self.headers, self.client_address.

    Without `expected_origin`, the expected origin is `scheme` plus the Host header, and only
    after the Host check passed.
    """
    if not isinstance(loopback_only, bool):
        raise TypeError("loopback_only must be True or False")
    if scheme not in ("http", "https"):
        raise ValueError("scheme must be 'http' or 'https'")
    _missing_choice(missing_origin)
    hosts = _host_set(port, allowed_hosts)
    fixed = None if expected_origin is None else _origin_list(expected_origin)
    _method(method)

    if loopback_only:
        local = check_loopback(client_address)
        if not local.ok:
            return local
    host = _header(headers, "host")
    if host is None or _lower(host) not in hosts:
        return _refuse("host")
    return check_same_origin_write(
        method,
        origin=_header(headers, "origin"),
        sec_fetch_site=_header(headers, "sec-fetch-site"),
        expected_origin=fixed if fixed is not None else f"{scheme}://{_lower(host)}",
        missing_origin=missing_origin,
    )


def _byte_limit(max_bytes: Any) -> int:
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 0:
        raise ValueError("max_bytes must be a whole number of bytes, 0 or more")
    return max_bytes


def _read_exact(stream: Any, count: int) -> bytes:
    parts = []
    left = count
    while left > 0:
        part = stream.read(left)
        if not part:
            break
        parts.append(part)
        left -= len(part)
    return b"".join(parts)


def _read_chunked(stream: Any, max_bytes: int) -> Decision:
    """Decode a chunked body. Each chunk is counted from its size line, before its bytes are read."""
    parts = []
    size = 0
    while True:
        line = stream.readline(_LINE_LIMIT + 1)
        if len(line) > _LINE_LIMIT or not line.endswith(b"\r\n"):
            return _refuse("bad-length")
        token = line[:-2].split(b";", 1)[0].strip(b" \t")
        if not re.fullmatch(rb"[0-9A-Fa-f]{1,16}", token):
            return _refuse("bad-length")
        count = int(token, 16)
        if count == 0:
            break
        size += count
        if size > max_bytes:
            return _refuse("too-large")
        data = _read_exact(stream, count)
        if len(data) != count or _read_exact(stream, 2) != b"\r\n":
            return _refuse("bad-length")
        parts.append(data)
    for _ in range(_TRAILER_LINES):
        line = stream.readline(_LINE_LIMIT + 1)
        if len(line) > _LINE_LIMIT or not line.endswith(b"\r\n"):
            return _refuse("bad-length")
        if line == b"\r\n":
            return Decision(True, body=b"".join(parts))
    return _refuse("bad-length")


def read_bounded(stream: Any, headers: Any, *, max_bytes: int) -> Decision:
    """Check 4. Read at most `max_bytes` bytes from a stream such as `self.rfile`.

    A declared Content-Length over the limit is refused before anything is read. A chunked body
    is decoded here and counted as it arrives, and the read stops at the limit.
    """
    _byte_limit(max_bytes)
    length = _header(headers, "content-length")
    encoding = _header(headers, "transfer-encoding")
    if encoding is not None:
        if length is not None or _lower(encoding).strip(" \t") != "chunked":
            return _refuse("bad-length")
        return _read_chunked(stream, max_bytes)
    if length is None:
        return Decision(True, body=b"")
    if not re.fullmatch(r"[0-9]+", length):
        return _refuse("bad-length")
    declared = int(length)
    if declared > max_bytes:
        return _refuse("too-large")
    data = _read_exact(stream, declared)
    return Decision(True, body=data) if len(data) == declared else _refuse("bad-length")


def _no_constant(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")


def read_json(stream: Any, headers: Any, *, max_bytes: int) -> Decision:
    """Check 4 for JSON. The type must be application/json (415), and the body one JSON object in UTF-8 (400)."""
    _byte_limit(max_bytes)
    content_type = _lower(_header(headers, "content-type") or "").split(";")[0].strip(" \t")
    if content_type != "application/json":
        return _refuse("not-json")
    read = read_bounded(stream, headers, max_bytes=max_bytes)
    if not read.ok:
        return read
    try:
        value = json.loads((read.body or b"").decode("utf-8", "strict"), parse_constant=_no_constant)
    except (ValueError, RecursionError):
        return _refuse("bad-json")
    return Decision(True, value=value) if isinstance(value, dict) else _refuse("bad-json")


def security_headers(
    *,
    referrer_policy: str = "strict-origin-when-cross-origin",
    frame: str = "DENY",
    permissions_policy: str = "camera=(), microphone=(), geolocation=()",
    hsts: bool = False,
) -> dict[str, str]:
    """The response headers every site sets. No Content-Security-Policy: that stays with each site."""
    if referrer_policy not in _REFERRER_POLICIES:
        raise ValueError(f"referrer_policy must be one of {', '.join(_REFERRER_POLICIES)}")
    if frame not in ("DENY", "SAMEORIGIN"):
        raise ValueError("frame must be 'DENY' or 'SAMEORIGIN'")
    if not isinstance(permissions_policy, str) or not re.fullmatch(r"[\x20-\x7e]+", permissions_policy):
        raise ValueError("permissions_policy must be one line of plain text")
    if not isinstance(hsts, bool):
        raise TypeError("hsts must be True or False")
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": referrer_policy,
        "X-Frame-Options": frame,
        "Permissions-Policy": permissions_policy,
        "Cross-Origin-Opener-Policy": "same-origin",
    }
    if hsts:
        headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
    return headers
