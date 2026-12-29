#!/usr/bin/env python3
"""Open report output files without following symlinked path components."""

from __future__ import annotations

import os
from pathlib import Path

_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_FILE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW


def _logical_cwd() -> Path:
    physical = Path.cwd()
    pwd = os.environ.get("PWD", "")
    if not pwd:
        return physical
    candidate = Path(pwd)
    if not candidate.is_absolute():
        return physical
    try:
        if os.path.samefile(candidate, physical):
            return candidate
    except OSError:
        pass
    return physical


def _path_error(exc: OSError, path: Path) -> OSError:
    return OSError(exc.errno, exc.strerror, str(path))


def _open_dir(path: Path, part: str, dir_fd: int) -> int:
    try:
        return os.open(part, _DIR_FLAGS, dir_fd=dir_fd)
    except FileNotFoundError:
        try:
            os.mkdir(part, 0o777, dir_fd=dir_fd)
        except FileExistsError:
            pass
        except OSError as exc:
            raise _path_error(exc, path) from exc
        try:
            return os.open(part, _DIR_FLAGS, dir_fd=dir_fd)
        except OSError as exc:
            raise _path_error(exc, path) from exc
    except OSError as exc:
        raise _path_error(exc, path) from exc


def open_secure_output(filename: str) -> int:
    """Open filename safely, creating missing parents without following symlinks."""
    out = Path(filename)
    if not out.is_absolute():
        out = _logical_cwd() / out
    if not out.is_absolute():
        raise OSError("output path is not absolute")

    dir_fd = os.open(os.sep, os.O_RDONLY | os.O_DIRECTORY)
    try:
        current = Path(os.sep)
        for part in out.parent.parts[1:]:
            current = current / part
            next_fd = _open_dir(current, part, dir_fd)
            os.close(dir_fd)
            dir_fd = next_fd
        try:
            return os.open(out.name, _FILE_FLAGS, 0o600, dir_fd=dir_fd)
        except OSError as exc:
            raise _path_error(exc, out) from exc
    finally:
        os.close(dir_fd)
