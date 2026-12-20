"""Filesystem operations for Run's local state and generated directories."""

import json
import os
from pathlib import Path
from shutil import rmtree
import stat
import tempfile
import time


def remove_tree(path, parent):
    """Remove a managed directory, including Windows read-only copies."""
    if (
        path.parent != parent
        or path.resolve() != path
        or path.is_symlink()
        or path.is_junction()
    ):
        raise ValueError(f"Unsafe generated directory: {path.name}")

    def retry_read_only(remove, filename, error):
        if (
            os.name != "nt"
            or not isinstance(error, PermissionError)
            or remove not in (os.rmdir, os.unlink)
        ):
            raise error
        child = Path(filename)
        if (
            child.is_symlink()
            or child.is_junction()
            or not child.resolve().is_relative_to(path)
            or not child.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY
        ):
            raise error
        child.chmod(stat.S_IWRITE)
        remove(child)

    if path.exists():
        rmtree(path, onexc=retry_read_only)


def read_json(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        for attempt in range(9):
            try:
                os.replace(name, path)
                break
            except OSError as error:
                if getattr(error, "winerror", None) not in (5, 32, 33) or attempt == 8:
                    raise
                time.sleep(0.025 * 2 ** min(attempt, 4))
    finally:
        Path(name).unlink(missing_ok=True)
