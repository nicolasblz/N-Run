"""Server-owned jobs shared by the CLI and the website."""


import json
import shutil
import threading
import uuid
import time
import traceback
from hashlib import sha256
from pathlib import Path

from .checksums import file_sha256, fit_inventory
from .classify_run import publication_lock, rename_directory
from .garmin_sync import synchronize, utc_now
from .managed_files import atomic_json, read_json, remove_tree


def recover_processing(root):
    workspace = root / ".run"
    journal = workspace / "process-publication.json"
    if not journal.exists():
        return
    state = read_json(journal, {})
    committed = state.get("committed", False)
    with publication_lock(workspace / "data.lock", timeout=60):
        for name in ("descriptions", "categorized", "data"):
            backup = workspace / (name + "-sync-previous")
            target = root / name
            if not backup.exists():
                if (
                    not committed
                    and "originals" in state
                    and name not in state["originals"]
                    and target.exists()
                ):
                    if target.is_symlink() or target.is_junction():
                        raise ValueError("Unsafe processing publication path.")
                    remove_tree(target, root)
                continue
            for path in (backup, target):
                if path.is_symlink() or path.is_junction():
                    raise ValueError("Unsafe processing publication path.")
            if committed:
                remove_tree(backup, workspace)
            else:
                if target.exists():
                    remove_tree(target, root)
                rename_directory(backup, target)
        journal.unlink()


def process(root, notify=lambda **kw: None):
    from .pipeline import run, code_hash
    from .classify_run import run_classification
    from .export_data import export
    from .analysis import Analytics

    root = Path(root).resolve()
    workspace = root / ".run"
    recover_processing(root)
    imported = read_json(workspace / "garmin-sync.json", {}).get("activities", {})
    expected = {a["file"]: a["sha256"] for a in imported.values()}
    actual = fit_inventory(root / "uncategorized")
    if not expected and not actual:
        from .export_data import initialize_empty

        initialize_empty(root)
        return dict(
            processed=0,
            generation=read_json(root / "data/manifest.json", {})["generation"],
        )
    if actual != expected:
        raise ValueError(
            "Activity sources must match the Garmin import registry. Run Sync activities to restore missing files."
        )
    inputs = {"uncategorized/" + name: digest for name, digest in actual.items()}
    context = root / "user/training_context.json"
    if context.exists():
        inputs[context.name] = sha256(
            json.dumps(read_json(context, {}), sort_keys=True).encode()
        ).hexdigest()
    inputs["garmin-sync.json"] = sha256(
        json.dumps(imported, sort_keys=True).encode()
    ).hexdigest()
    events_path = root / "user/events.csv"
    if events_path.exists():
        inputs[events_path.name] = file_sha256(events_path)
    from .config import load_config

    inputs["configuration"] = load_config(root).__dict__
    fingerprint = sha256(
        json.dumps(
            dict(inputs=inputs, code=code_hash("process")), sort_keys=True
        ).encode()
    ).hexdigest()
    previous = read_json(workspace / "process-fingerprint.json", {})
    manifest = read_json(root / "data/manifest.json", {})
    if (
        previous.get("fingerprint") == fingerprint
        and manifest.get("hashes")
        and all(
            (root / "data" / (name + ".csv")).exists()
            and file_sha256((root / "data" / (name + ".csv")))
            == digest
            for name, digest in manifest["hashes"].items()
        )
    ):
        return dict(processed=len(actual), generation=manifest["generation"])
    build = workspace / "process-build"
    if (
        build.is_symlink()
        or build.is_junction()
        or build.resolve().parent != workspace.resolve()
    ):
        raise ValueError("Unsafe processing workspace.")
    if (
        build.exists()
        and read_json(build / "input-fingerprint.json", {}).get("fingerprint")
        != fingerprint
    ):
        remove_tree(build, workspace)
    build.mkdir(exist_ok=True)
    completed = False
    try:
        for name in ("uncategorized", "user", "descriptions", "categorized", "data"):
            if (root / name).exists() and not (build / name).exists():
                shutil.copytree(
                    root / name,
                    build / name,
                    ignore=shutil.ignore_patterns("garmin-api-key.txt"),
                )
        (build / ".run").mkdir(exist_ok=True)
        for name in (
            "garmin-sync.json",
            "progress-cache.json",
            "efforts-cache.json",
            "event-matches.json",
        ):
            if (workspace / name).exists() and not (build / ".run" / name).exists():
                shutil.copy2(workspace / name, build / ".run" / name)
        atomic_json(build / "input-fingerprint.json", dict(fingerprint=fingerprint))
        if (
            previous.get("fingerprint") != fingerprint
            or not (build / "data/manifest.json").exists()
        ):
            notify(stage="Describing activities", completed=0, total=len(actual))
            atomic_json(
                build / "descriptions/manifest.json",
                run(
                    build,
                    notify=lambda **kw: notify(stage="Describing activities", **kw),
                ),
            )
            notify(stage="Classifying activities", completed=0, total=2)
            run_classification(
                build, notify=lambda **kw: notify(stage="Classifying activities", **kw)
            )
            notify(stage="Building analytical tables", completed=0, total=len(actual))
            result = export(build, notify=notify)
            if result["errors"]:
                raise ValueError("Some activities could not be exported.")
        notify(stage="Loading analytical tables", completed=None, total=None)
        analytics = Analytics(build / "data")
        notify(stage="Calculating progress", completed=None, total=None)
        analytics.progress(
            notify=lambda **kw: notify(stage="Calculating progress", **kw)
        )
        notify(stage="Calculating records", completed=None, total=None)
        analytics.selected_efforts(
            notify=lambda **kw: notify(stage="Calculating records", **kw)
        )
        # Publish the three derived directories together under the data lock.
        notify(stage="Publishing results", completed=0, total=3)
        backups = []
        published = []
        with publication_lock(workspace / "data.lock", timeout=60):
            atomic_json(
                workspace / "process-publication.json",
                dict(
                    committed=False,
                    originals=[
                        name
                        for name in ("descriptions", "categorized", "data")
                        if (root / name).exists()
                    ],
                ),
            )
            try:
                for name in ("descriptions", "categorized", "data"):
                    backup = workspace / (name + "-sync-previous")
                    if backup.exists():
                        raise ValueError("Unresolved processing backup.")
                    if (root / name).exists():
                        rename_directory(root / name, backup)
                        backups.append((name, backup))
                    rename_directory(build / name, root / name)
                    published.append(name)
                    notify(
                        stage="Publishing results", completed=len(published), total=3
                    )
            except BaseException:
                for name in reversed(published):
                    rename_directory(root / name, build / name)
                for name, backup in reversed(backups):
                    rename_directory(backup, root / name)
                (workspace / "process-publication.json").unlink(missing_ok=True)
                raise
            atomic_json(workspace / "process-publication.json", dict(committed=True))
            for _, backup in backups:
                remove_tree(backup, workspace)
            (workspace / "process-publication.json").unlink()
        # Caches are disposable; a cache write must not turn a committed publication into a failed job.
        for name in ("progress-cache.json", "efforts-cache.json", "event-matches.json"):
            try:
                shutil.copy2(build / ".run" / name, workspace / name)
            except OSError:
                pass
        try:
            atomic_json(
                workspace / "process-fingerprint.json", dict(fingerprint=fingerprint)
            )
        except OSError:
            pass
        completed = True
        return dict(processed=len(analytics.sessions), generation=analytics.generation)
    finally:
        if completed and build.exists():
            try:
                remove_tree(build, workspace)
            except OSError:
                pass


class SyncJobs:
    def __init__(self, root):
        self.root = Path(root)
        self.path = self.root / ".run/sync-job.json"
        self.lock = threading.Lock()

    def status(self):
        state = read_json(self.path, dict(status="idle"))
        if state.get("status") == "running" and not self.lock.locked():
            try:
                with publication_lock(self.root / ".run/sync.lock"):
                    state = read_json(self.path, dict(status="idle"))
                    if state.get("status") == "running":
                        state.update(
                            status="error",
                            stage="Interrupted",
                            error="The previous job was interrupted. Retry to resume.",
                        )
                        atomic_json(self.path, state)
            except ValueError:
                pass
        state["last_success_utc"] = read_json(
            self.root / ".run/garmin-sync.json", {}
        ).get("last_success_utc")
        return state

    def _run(self, action, state):
        last_write = 0

        def notify(**values):
            nonlocal last_write
            changed_stage = values.get("stage", state.get("stage")) != state.get(
                "stage"
            )
            if changed_stage:
                values.setdefault("completed", None)
                values.setdefault("total", None)
            state.update(values)
            now = time.monotonic()
            if (
                changed_stage
                or "status" in values
                or values.get("completed") == 0
                or (
                    values.get("total") is not None
                    and values.get("completed") == values["total"]
                )
                or now - last_write >= 0.5
            ):
                atomic_json(self.path, state)
                last_write = now

        try:
            if action in ("sync-weather", "sync-temperatures"):
                from .weather import enrich

                result = enrich(self.root, notify=notify)
                state["weather_result"] = result
                state["process_result"] = dict(generation=result["generation"])
            else:
                state["import_result"] = synchronize(self.root, notify=notify)
                state["process_result"] = process(self.root, notify)
                from .gear import apply_references

                apply_references(self.root)
            notify(status="complete", stage="Complete", finished_utc=utc_now())
        except Exception as error:
            failed_stage = state.get("stage", "Synchronization")
            diagnostic = dict(
                id=state.get("id"),
                action=action,
                stage=failed_stage,
                error_type=type(error).__name__,
                frames=[
                    dict(
                        file=Path(frame.filename).name,
                        line=frame.lineno,
                        function=frame.name,
                    )
                    for frame in traceback.extract_tb(error.__traceback__)
                ],
            )
            try:
                atomic_json(self.root / ".run/sync-error.json", diagnostic)
            except OSError:
                pass
            from .garmin_sync import GarminError

            public_error = (
                str(error)
                if isinstance(error, GarminError)
                else f"Failed while {failed_stage.lower()}. Retry to resume."
            )
            if isinstance(error, ValueError) and str(error).startswith(
                (
                    "Add your Garmin",
                    "Enter a valid Garmin",
                    "This history belongs",
                    "Invalid events.csv",
                    "Invalid or duplicate event",
                )
            ):
                public_error = str(error)
            notify(
                status="error",
                stage="Failed",
                failed_stage=failed_stage,
                error=public_error,
                finished_utc=utc_now(),
            )
            raise
        return state

    def execute(self, action):
        if action not in ("sync-activities", "sync-weather", "sync-temperatures"):
            raise ValueError("Unknown synchronization action.")
        self.path.parent.mkdir(exist_ok=True)
        with self.lock, publication_lock(self.root / ".run/sync.lock"):
            state = dict(
                id=uuid.uuid4().hex,
                action=action,
                status="running",
                stage="Starting",
                started_utc=utc_now(),
            )
            atomic_json(self.path, state)
            return self._run(action, state)

    def start(self, action):
        if action not in ("sync-activities", "sync-weather", "sync-temperatures"):
            raise ValueError("Unknown synchronization action.")
        if not self.lock.acquire(blocking=False):
            raise ValueError("A synchronization job is already running.")
        context = publication_lock(self.root / ".run/sync.lock")
        acquired = False
        try:
            context.__enter__()
            acquired = True
            state = dict(
                id=uuid.uuid4().hex,
                action=action,
                status="running",
                stage="Starting",
                started_utc=utc_now(),
            )
            atomic_json(self.path, state)
        except BaseException:
            if acquired:
                context.__exit__(None, None, None)
            self.lock.release()
            raise

        def worker():
            try:
                self._run(action, state)
            except Exception:
                pass  # The durable job state contains the public error.
            finally:
                context.__exit__(None, None, None)
                self.lock.release()

        threading.Thread(target=worker, daemon=True).start()
        return state.copy()
