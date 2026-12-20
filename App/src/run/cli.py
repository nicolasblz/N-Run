import argparse
import json
import sys
from pathlib import Path


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Synchronize Garmin activities and serve Run"
    )
    parser.add_argument(
        "command",
        choices=["serve", "sync-activities", "sync-weather", "sync-temperatures"],
    )
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args(argv)
    try:
        root = args.root.resolve()
        if args.command == "serve":
            from .web import serve
            from .config import load_config

            serve(root, args.port or load_config(root).port)
        else:
            from .sync_jobs import SyncJobs

            result = SyncJobs(root).execute(args.command)
            print(json.dumps(result))
            return int(bool(result.get("import_result", {}).get("errors")))
        return 0
    except (ValueError, OSError, RuntimeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
