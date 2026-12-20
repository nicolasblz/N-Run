"""Atomic, checked results reusable across server restarts."""

from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
from threading import Lock
import time

from .managed_files import atomic_json

_locks = {}
_guard = Lock()


def signature(path):
    path = Path(path)
    if not path.exists():
        return None
    stat = path.stat()
    return [stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]


@lru_cache(maxsize=1)
def source_version():
    digest = sha256()
    for path in sorted(Path(__file__).parent.glob("*.py")):
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def checksum(value):
    return sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def cached_result(path, key, build, *, max_age=None, update=None):
    path = Path(path)
    with _guard:
        lock = _locks.setdefault(str(path.resolve()), Lock())
    with lock:
        current = key() if callable(key) else key
        expected = checksum([source_version(), current])
        reusable = False
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            reusable = (saved["key"] == expected
                        and saved["digest"] == checksum(saved["value"])
                        and (max_age is None or 0 <= time.time() - saved["created"] < max_age))
        except (OSError, ValueError, KeyError, TypeError):
            pass
        if reusable:
            if update is None:
                return saved["value"]
            value = update(saved["value"])
            if value == saved["value"]:
                return value
        else:
            value = build()
        current = key() if callable(key) else key
        try:
            atomic_json(path, dict(key=checksum([source_version(), current]),
                                   value=value, digest=checksum(value), created=time.time()))
        except OSError:
            pass
        return value
