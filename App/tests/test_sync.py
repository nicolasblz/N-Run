import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from run.garmin_sync import synchronize, fit_payload, running_type_ids, GarminError
from run.managed_files import atomic_json
from run.sync_jobs import SyncJobs


class SyncTests(unittest.TestCase):
    def test_first_launch_has_a_valid_empty_dashboard(self):
        from run.export_data import initialize_empty
        from run.analysis import Analytics

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            initialize_empty(root)
            manifest = (root / "data/manifest.json").read_bytes()
            analytics = Analytics(root / "data")
            self.assertEqual(analytics.dashboard()["sessions"], [])
            self.assertEqual(analytics.progress()["cardiac"], [])
            self.assertEqual(analytics.selected_efforts(), [])
            initialize_empty(root)
            self.assertEqual((root / "data/manifest.json").read_bytes(), manifest)

    def test_empty_project_imports_all_then_downloads_only_missing_ids(self):
        class Client:
            def __init__(self):
                self.ids = [1, 2]
                self.downloads = []

            def get(self, path, params=None):
                if "activityTypes" in path:
                    return [dict(key="running")]
                if params["start"]:
                    return []
                return [
                    dict(
                        activityId=i,
                        startTimeLocal=(
                            "2024-12-01 12:00:00"
                            if i == 3
                            else f"2025-01-{i:02d} 12:00:00"
                        ),
                        activityName="Run",
                        activityType=dict(typeKey="running"),
                    )
                    for i in self.ids
                ]

            def request(self, path):
                aid = int(path.rsplit("/", 1)[1])
                self.downloads.append(aid)
                return bytes([aid])

        client = Client()
        with (
            tempfile.TemporaryDirectory() as temp,
            patch("run.garmin_sync.time.sleep"),
            patch(
                "run.garmin_sync.fit_payload",
                side_effect=lambda raw: (raw, "run.fit", {}),
            ),
        ):
            root = Path(temp)
            self.assertEqual(synchronize(root, client=client)["downloaded"], 2)
            self.assertEqual(client.downloads, [1, 2])
            self.assertEqual(synchronize(root, client=client)["downloaded"], 0)
            self.assertEqual(client.downloads, [1, 2])
            # An older activity uploaded later must still be discovered.
            client.ids.append(3)
            self.assertEqual(synchronize(root, client=client)["downloaded"], 1)
            self.assertEqual(client.downloads, [1, 2, 3])
            registry = json.loads((root / ".run/garmin-sync.json").read_text())
            (root / "uncategorized" / registry["activities"]["1"]["file"]).unlink()
            self.assertEqual(synchronize(root, client=client)["downloaded"], 1)
            self.assertEqual(client.downloads, [1, 2, 3, 1])

    def test_processing_rejects_files_outside_the_garmin_registry(self):
        from run.sync_jobs import process

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / ".run").mkdir()
            source = root / "uncategorized/manual/run.fit"
            source.parent.mkdir(parents=True)
            source.write_bytes(b"fit")
            with self.assertRaisesRegex(ValueError, "Garmin import registry"):
                process(root)

    def test_activity_sync_processes_without_weather(self):
        for action in ("sync-activities",):
            with self.subTest(action=action), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                with (
                    patch(
                        "run.sync_jobs.synchronize", return_value={"errors": 0}
                    ) as sync,
                    patch(
                        "run.sync_jobs.process", return_value={"generation": "test"}
                    ) as process,
                    patch(
                        "run.weather.enrich",
                        side_effect=AssertionError("Weather must remain explicit"),
                    ),
                ):
                    self.assertEqual(
                        SyncJobs(root).execute(action)["status"], "complete"
                    )
                    sync.assert_called_once()
                    process.assert_called_once()

    def test_weather_action_does_not_import_classify_or_fit(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with (
                patch(
                    "run.weather.enrich",
                    return_value={"requested": 0, "missing": [], "generation": "test"},
                ) as weather,
                patch("run.analysis.Analytics") as analytics,
                patch(
                    "run.sync_jobs.synchronize",
                    side_effect=AssertionError("No Garmin access"),
                ),
                patch(
                    "run.sync_jobs.process",
                    side_effect=AssertionError("No classification"),
                ),
            ):
                self.assertEqual(
                    SyncJobs(root).execute("sync-weather")["status"], "complete"
                )
                weather.assert_called_once()
                analytics.assert_not_called()

    def test_atomic_state_retries_temporary_windows_sharing_errors(self):
        import os

        replace = os.replace
        calls = []

        def busy_then_replace(source, target):
            calls.append(target)
            if len(calls) < 3:
                error = PermissionError("Busy")
                error.winerror = 5
                raise error
            replace(source, target)

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "state.json"
            with (
                patch("run.managed_files.os.replace", side_effect=busy_then_replace),
                patch("run.managed_files.time.sleep"),
            ):
                atomic_json(path, dict(status="complete"))
            self.assertEqual(json.loads(path.read_text()), dict(status="complete"))
            self.assertEqual(len(calls), 3)

    def test_interrupted_publication_restores_previous_generation(self):
        from run.sync_jobs import recover_processing

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / ".run"
            workspace.mkdir()
            for name in ("data", "categorized", "descriptions"):
                old = workspace / (name + "-sync-previous")
                old.mkdir()
                (old / "marker").write_text("old")
                new = root / name
                new.mkdir()
                (new / "marker").write_text("new")
            atomic_json(workspace / "process-publication.json", dict(committed=False))
            recover_processing(root)
            for name in ("data", "categorized", "descriptions"):
                self.assertEqual((root / name / "marker").read_text(), "old")
            self.assertFalse((workspace / "process-publication.json").exists())

    def test_taxonomy_includes_nested_running_only(self):
        types = [
            dict(key="running"),
            dict(key="track_running", parent="running"),
            dict(key="indoor_track", parent="track_running"),
            dict(key="walking"),
        ]
        self.assertEqual(
            running_type_ids(types), {"running", "track_running", "indoor_track"}
        )

    def test_archive_traversal_and_corruption_rejected(self):
        for name in ("../run.fit", "/run.fit", "C:/run.fit"):
            payload = io.BytesIO()
            with zipfile.ZipFile(payload, "w") as z:
                z.writestr(name, b"invalid")
            with self.assertRaises(GarminError):
                fit_payload(payload.getvalue())
        with self.assertRaises(GarminError):
            fit_payload(b"invalid")

    def test_pagination_dedup_and_retries_without_a_date_cutoff(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "user").mkdir()
            (root / "uncategorized").mkdir()
            registry = {}
            for i in range(3):
                path = root / "uncategorized" / f"261113_{i + 1}" / "run.fit"
                path.parent.mkdir()
                path.write_bytes(bytes([i]))
                from hashlib import sha256

                registry[str(i + 1)] = dict(
                    file=path.relative_to(root / "uncategorized").as_posix(),
                    sha256=sha256(path.read_bytes()).hexdigest(),
                    date="2026-11-13 12:00:00",
                    title="Test",
                    type={"typeKey": "running"},
                )
            atomic_json(
                root / ".run/garmin-sync.json", dict(activities=registry, failed={})
            )

            def row(i, kind="running"):
                return dict(
                    activityId=i,
                    startTimeLocal="2026-11-13 12:00:00",
                    activityName="Test",
                    activityType=dict(typeKey=kind),
                )

            class Client:
                def __init__(self):
                    self.calls = []

                def get(self, path, params=None):
                    self.calls.append((path, params))
                    if "activityTypes" in path:
                        return [
                            dict(key="running"),
                            dict(key="track_running", parent="running"),
                        ]
                    if params["start"] == 0:
                        return [row(1), row(4, "walking")]
                    if params["start"] == 2:
                        return [row(2, "track_running")]
                    return []

            client = Client()
            with patch("run.garmin_sync.time.sleep"):
                counts = synchronize(root, client=client)
                again = synchronize(root, client=client)
            self.assertEqual(counts, dict(found=2, existing=2, downloaded=0, errors=0))
            self.assertEqual(counts, again)
            self.assertTrue(
                all("startDate" not in params for _, params in client.calls if params)
            )
            state = json.loads((root / ".run/garmin-sync.json").read_text())
            state["failed"] = {"3": row(3)}
            atomic_json(root / ".run/garmin-sync.json", state)
            with patch("run.garmin_sync.time.sleep"):
                self.assertEqual(synchronize(root, client=client)["existing"], 3)

    def test_failed_import_is_persisted_and_retryable(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "user").mkdir()

            class Client:
                def get(self, path, params=None):
                    if "activityTypes" in path:
                        return [dict(key="running")]
                    return (
                        [
                            dict(
                                activityId=1,
                                startTimeLocal="2026-01-01 00:00:00",
                                activityType=dict(typeKey="running"),
                            )
                        ]
                        if params["start"] == 0
                        else []
                    )

                def request(self, path):
                    raise GarminError("Offline")

            with patch("run.garmin_sync.time.sleep"):
                self.assertEqual(synchronize(root, client=Client())["errors"], 1)
            state = json.loads((root / ".run/garmin-sync.json").read_text())
            self.assertIn("1", state["failed"])
            self.assertNotIn("last_success_utc", state)

    def test_parallel_jobs_rejected_and_errors_do_not_leak_secrets(self):
        from threading import Event

        entered = Event()
        release = Event()

        def work(*args, **kw):
            entered.set()
            release.wait(3)
            raise RuntimeError("SECRET")

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / ".run").mkdir()
            jobs = SyncJobs(root)
            with patch("run.sync_jobs.synchronize", side_effect=work):
                jobs.start("sync-activities")
                self.assertTrue(entered.wait(2))
                with self.assertRaises(ValueError):
                    jobs.start("sync-activities")
                release.set()
                import time

                deadline = time.monotonic() + 3
                while jobs.lock.locked() and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(jobs.status()["status"], "error")
                self.assertNotIn("SECRET", jobs.path.read_text())
