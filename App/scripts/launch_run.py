"""Start the local website from the desktop launcher."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler
import webbrowser

URL = "http://127.0.0.1:8765/"


def available(root=None, url=None):
    url = url or URL
    opener = build_opener(ProxyHandler({}))
    try:
        with opener.open(url + "api/sync/status", timeout=2) as response:
            state = json.load(response)
        with opener.open(url, timeout=2) as response:
            page = response.read(65536).decode("utf-8")
        if state.get("sync_api_version") != 1 or "<title>N-Run</title>" not in page:
            raise RuntimeError(f"Another application is using {url}")
        if root is not None:
            from run.config import workspace_id
            from run.fingerprints import server_version

            with opener.open(url + "api/instance", timeout=2) as response:
                identity = json.load(response)
            if identity.get("workspace") != workspace_id(root):
                raise RuntimeError(
                    "Another Run folder is using this port. Choose another port in user/config.json."
                )
            if identity.get("version") != server_version():
                raise RuntimeError(
                    "Run has been updated. Stop the existing server, then launch it again. Let any active synchronization finish first."
                )
        return True
    except HTTPError as error:
        raise RuntimeError(
            "The configured port is occupied or an older Run server is running. Stop it after synchronization finishes, then retry."
        ) from error
    except (OSError, TimeoutError):
        return False
    except (ValueError, AttributeError) as error:
        raise RuntimeError(f"Another application is using {url}") from error


def launch(root):
    from run.config import load_config

    port = load_config(root).port
    url = f"http://127.0.0.1:{port}/"
    if not available(root, url):
        workspace = root / ".run"
        workspace.mkdir(exist_ok=True)
        log = workspace / "server.log"
        print("Starting Run...", flush=True)
        with log.open("a", encoding="utf-8") as stream:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "run",
                    "serve",
                    "--root",
                    str(root),
                    "--port",
                    str(port),
                ],
                cwd=root,
                stdin=subprocess.DEVNULL,
                stdout=stream,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        deadline = time.monotonic() + 120
        while not available(root, url):
            if process.poll() is not None:
                raise RuntimeError(f"Run could not start. See {log}")
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    f"Run is still starting. Try again shortly. See {log}"
                )
            time.sleep(0.5)
    if not webbrowser.open(url):
        print(f"Open {url} in your browser.")


def main():
    try:
        launch(Path.cwd())
        return 0
    except (OSError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
