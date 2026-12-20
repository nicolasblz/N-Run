"""Content checksums with bounded memory, including large analytical tables."""

from hashlib import file_digest


def file_sha256(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def fit_inventory(directory):
    """Hash each original once per verification pass, keyed by its relative path."""
    return {
        path.relative_to(directory).as_posix(): file_sha256(path)
        for path in directory.rglob("*.fit")
    }
