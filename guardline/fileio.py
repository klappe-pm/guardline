"""Read a small configuration or rule file without hanging, and without reading it all.

A path named on a command line is the author's choice, so it can be a FIFO that never
produces data, a device, or a file far larger than any real configuration. Reading it
with ``Path.read_text`` would block the hook or fill memory.

The read itself is ``read_regular`` from the vendored Safe Files copy in
``guardline/_safe_files.py`` (MIT). This module keeps guardline's own messages and
error types, so callers see the same refusals as before.
"""

from __future__ import annotations

import errno
import os
from pathlib import Path

from guardline._safe_files import SafeFileError, read_regular

MAX_FILE_BYTES = 1024 * 1024
"""Largest configuration or rule file guardline reads, in bytes."""


class FileRefused(Exception):
    """The path is not a small regular file. ``str(error)`` says why, and never names content."""


def read_small_file(path: str | Path, limit: int = MAX_FILE_BYTES, *, follow: bool = True) -> bytes:
    """Return the bytes of a regular file of at most ``limit`` bytes.

    The file is opened without blocking, so a FIFO with no writer returns at once and is
    then refused, and its type is checked on the open descriptor rather than on the path.

    Args:
        path: the file to read.
        limit: the largest size accepted, in bytes.
        follow: when False, a path whose last part is a symbolic link is refused instead
            of followed. Links in the folders above it are followed as the system does.

    Raises:
        FileRefused: the path is not a regular file, the file is larger than ``limit``,
            or the path is a symbolic link and ``follow`` is False.
        OSError: the file cannot be opened or read.
    """
    try:
        return read_regular(path, max_bytes=limit, links="resolve" if follow else "refuse")
    except SafeFileError as error:
        if error.reason == "link" and not follow:
            raise FileRefused("a symbolic link") from None
        if isinstance(error.__cause__, OSError):
            # Refused while opening: guardline reports the system's own error, as before.
            raise error.__cause__ from None
        if error.reason == "too-large":
            raise FileRefused(f"larger than {limit} bytes") from None
        if os.path.isdir(path):
            # A folder opens, and guardline then reported the error of reading it, as before.
            raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR)) from None
        raise FileRefused("not a regular file") from None
