"""Cache dependencies follow local imports, excluding orchestration-only modules."""

import ast
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

STAGES = {
    "description": ("pipeline",),
    "classification": ("classify_run",),
    "export": ("export_data",),
    "progress": ("analysis",),
    "efforts": ("effort_selection",),
    "process": ("sync_jobs",),
}


@lru_cache(maxsize=128)
def local_imports(payload):
    operational = {"publication_lock", "rename_directory", "code_hash"}
    return sorted(
        {
            n.module
            for n in ast.walk(ast.parse(payload))
            if isinstance(n, ast.ImportFrom)
            and n.level == 1
            and n.module
            and not all(alias.name in operational for alias in n.names)
        }
    )


def source_hash(stage="process", directory=None):
    directory = directory or Path(__file__).parent
    pending = list(STAGES[stage])
    visited = set()
    digest = sha256()
    while pending:
        name = pending.pop()
        if name in visited or name == "fingerprints":
            continue
        visited.add(name)
        path = directory / (name + ".py")
        payload = path.read_bytes()
        digest.update(name.encode())
        digest.update(payload)
        imports = local_imports(payload)
        pending.extend(reversed(imports))
    digest.update(Path(__file__).read_bytes())
    return digest.hexdigest()


def server_version():
    digest = sha256()
    for path in sorted(Path(__file__).parent.glob("*.py")):
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()
