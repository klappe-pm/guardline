"""The vendored copies listed in vendored.json are unchanged, and fileio keeps its own refusals."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import socket
import tempfile
from pathlib import Path

import pytest

import guardline
from guardline.fileio import FileRefused, read_small_file
from tests.conftest import ROOT

RECORD = json.loads((ROOT / "vendored.json").read_text(encoding="utf-8"))
PACKAGE = Path(guardline.__file__).resolve().parent
FILES = [entry for component in RECORD["components"] for entry in component["files"]]


@pytest.mark.parametrize("entry", FILES, ids=[entry["to"] for entry in FILES])
def test_a_vendored_file_is_unchanged(entry: dict[str, str]) -> None:
    # The package's own folder, so the check also holds for an installed wheel.
    data = (PACKAGE.parent / entry["to"]).read_bytes()
    assert hashlib.sha256(data).hexdigest() == entry["sha256"]


def test_every_vendored_module_is_recorded() -> None:
    present = {
        f"guardline/{path.name}"
        for path in PACKAGE.glob("_*.py")
        if not (path.name.startswith("__") and path.name.endswith("__.py"))
    }
    assert present == {entry["to"] for entry in FILES}


def test_every_vendored_component_is_mit_licensed() -> None:
    for component in RECORD["components"]:
        assert component["license"] == "MIT", component["name"]


def test_a_folder_and_a_large_file_are_refused_as_before(tmp_path: Path) -> None:
    with pytest.raises(IsADirectoryError):
        read_small_file(tmp_path)
    if hasattr(os, "mkfifo"):
        fifo = tmp_path / "settings.fifo"
        os.mkfifo(fifo)
        with pytest.raises(FileRefused) as refused:
            read_small_file(fifo)
        assert str(refused.value) == "not a regular file"
    large = tmp_path / "large.toml"
    large.write_bytes(b"a" * 11)
    with pytest.raises(FileRefused) as raised:
        read_small_file(large, 10)
    assert str(raised.value) == "larger than 10 bytes"
    assert str(tmp_path) not in str(raised.value)
    large.write_bytes(b"a" * 10)
    assert read_small_file(large, 10) == b"a" * 10


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symbolic links")
def test_a_followed_link_loop_is_the_system_error_as_before(tmp_path: Path) -> None:
    loop = tmp_path / "loop.toml"
    loop.symlink_to(loop)
    with pytest.raises(OSError) as raised:
        read_small_file(loop)
    assert type(raised.value) is OSError
    assert raised.value.errno == errno.ELOOP
    with pytest.raises(FileRefused, match="a symbolic link"):
        read_small_file(loop, follow=False)


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="needs a Unix socket")
def test_a_socket_is_the_system_error_as_before() -> None:
    # A short folder: a socket path is limited to about 100 bytes.
    folder = Path(tempfile.mkdtemp(dir="/tmp"))
    try:
        path = folder / "s"
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(path))
            with pytest.raises(OSError) as raised:
                read_small_file(path)
        assert not isinstance(raised.value, FileRefused)
        assert raised.value.errno in (errno.ENXIO, errno.EOPNOTSUPP)
    finally:
        shutil.rmtree(folder)
