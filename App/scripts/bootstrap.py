"""Create the local Python environment and install exactly the project dependencies."""

import json
import os
from pathlib import Path
import subprocess
import sys
import venv


def prepare(root):
    if sys.version_info < (3, 12):
        raise SystemExit("Run requires Python 3.12 or newer.")
    root = Path(root).resolve()
    environment = root / ".venv"
    python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.exists():
        venv.EnvBuilder(with_pip=True).create(environment)
    stamp = environment / "run-install.txt"
    requirements = (root / "pyproject.toml").read_text(encoding="utf-8")
    install_state = json.dumps(
        dict(root=str(root), requirements=requirements), sort_keys=True
    )
    if not stamp.exists() or stamp.read_text(encoding="utf-8") != install_state:
        subprocess.run(
            [
                str(python),
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "-e",
                str(root),
            ],
            check=True,
        )
        stamp.write_text(install_state, encoding="utf-8")
    (root / "user").mkdir(exist_ok=True)
    return python


def main():
    root = Path(__file__).resolve().parents[1]
    python = prepare(root)
    subprocess.run(
        [str(python), "-B", str(root / "scripts/launch_run.py")],
        cwd=root,
        check=True,
    )


if __name__ == "__main__":
    main()
