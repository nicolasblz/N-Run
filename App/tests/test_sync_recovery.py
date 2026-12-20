import json
from hashlib import sha256
import os
from pathlib import Path
import stat
import tempfile
from threading import Event, Thread
import unittest
from unittest.mock import patch

from run.classify_run import publication_lock
from run.export_data import initialize_empty
from run.managed_files import atomic_json, remove_tree
from run.sync_jobs import process, SyncJobs, recover_processing


class RecoveryTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows read-only directory attributes")
    def test_cleanup_removes_read_only_classification_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp).resolve()
            backup = workspace / "classified-previous"
            session = backup / "easy" / "session"
            session.mkdir(parents=True)
            copy = session / "run.fit"
            copy.write_bytes(b"copy")
            for path in (copy, session, session.parent, backup):
                path.chmod(stat.S_IREAD)
            source = workspace / "original.fit"
            source.write_bytes(b"original")

            remove_tree(backup, workspace)

            self.assertFalse(backup.exists())
            self.assertEqual(source.read_bytes(), b"original")

    def test_busy_data_lock_waits_and_sync_lock_remains_nonblocking(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "lock"
            entered = Event()
            release = Event()

            def holder():
                with publication_lock(path):
                    entered.set()
                    release.wait(3)

            thread = Thread(target=holder)
            thread.start()
            self.assertTrue(entered.wait(2))
            try:
                with self.assertRaises(ValueError):
                    with publication_lock(path):
                        pass
                release.set()
                with publication_lock(path, timeout=2):
                    pass
            finally:
                release.set()
                thread.join()

    def test_failed_processing_keeps_work_and_retry_publishes_consistently(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            initialize_empty(root)
            fit = root / "uncategorized/s/run.fit"
            fit.parent.mkdir(parents=True)
            fit.write_bytes(b"original")
            atomic_json(
                root / ".run/garmin-sync.json",
                dict(
                    activities={
                        "1": dict(
                            file="s/run.fit", sha256=sha256(b"original").hexdigest()
                        )
                    }
                ),
            )
            for name in ("descriptions", "categorized"):
                (root / name).mkdir()
                atomic_json(root / name / "manifest.json", dict(marker="previous"))
            old = (root / "data/manifest.json").read_bytes()

            def describe(build, **kw):
                return dict(marker="reconstructed")

            with (
                patch("run.pipeline.run", side_effect=describe),
                patch("run.classify_run.run_classification"),
                patch(
                    "run.export_data.export",
                    side_effect=RuntimeError("Interrupted"),
                ),
            ):
                with self.assertRaises(RuntimeError):
                    process(root)
            build = root / ".run/process-build"
            self.assertEqual(
                json.loads((build / "descriptions/manifest.json").read_text())[
                    "marker"
                ],
                "reconstructed",
            )
            self.assertEqual((root / "data/manifest.json").read_bytes(), old)
            self.assertEqual(
                json.loads((root / "descriptions/manifest.json").read_text())["marker"],
                "previous",
            )

            def resume(build, **kw):
                self.assertEqual(
                    json.loads((build / "descriptions/manifest.json").read_text())[
                        "marker"
                    ],
                    "reconstructed",
                )
                return dict(marker="reused")

            with (
                patch("run.pipeline.run", side_effect=resume),
                patch("run.classify_run.run_classification"),
                patch("run.export_data.export", return_value={"errors": []}),
                patch("run.analysis.Analytics") as analytics,
            ):
                analytics.return_value.sessions = [dict(session_id="s")]
                analytics.return_value.generation = "test"
                process(root)
            self.assertFalse(build.exists())
            self.assertEqual(
                json.loads((root / "descriptions/manifest.json").read_text())["marker"],
                "reused",
            )
            self.assertEqual(fit.read_bytes(), b"original")

    def test_interruption_halfway_through_publication_rolls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / ".run"
            workspace.mkdir()
            # Only the first directory has been replaced when the process dies.
            old = workspace / "descriptions-sync-previous"
            old.mkdir()
            (old / "value").write_text("old")
            target = root / "descriptions"
            target.mkdir()
            (target / "value").write_text("new")
            for name in ("data", "categorized"):
                (root / name).mkdir()
                (root / name / "value").write_text("old")
            atomic_json(workspace / "process-publication.json", dict(committed=False))
            recover_processing(root)
            recover_processing(root)
            self.assertTrue(
                all(
                    (root / n / "value").read_text() == "old"
                    for n in ("descriptions", "data", "categorized")
                )
            )

    def test_failure_records_stage_and_safe_diagnostic_then_allows_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            jobs = SyncJobs(Path(tmp))

            def fail(root, notify):
                notify(stage="Building analytical tables")
                raise RuntimeError("SECRET")

            with (
                patch("run.sync_jobs.synchronize", return_value={}),
                patch("run.sync_jobs.process", side_effect=fail),
            ):
                with self.assertRaises(RuntimeError):
                    jobs.execute("sync-activities")
            state = jobs.status()
            self.assertEqual(state["status"], "error")
            self.assertEqual(state["failed_stage"], "Building analytical tables")
            diagnostic = (Path(tmp) / ".run/sync-error.json").read_text()
            self.assertNotIn("SECRET", diagnostic)
            self.assertTrue(json.loads(diagnostic)["frames"])
            with (
                patch("run.sync_jobs.synchronize", return_value={}),
                patch("run.sync_jobs.process", return_value={"generation": "ok"}),
            ):
                self.assertEqual(jobs.execute("sync-activities")["status"], "complete")

    def test_first_publication_interruption_removes_new_uncommitted_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / ".run"
            workspace.mkdir()
            (root / "categorized").mkdir()
            (root / "categorized/new").write_text("partial")
            atomic_json(
                workspace / "process-publication.json",
                dict(committed=False, originals=[]),
            )
            recover_processing(root)
            self.assertFalse((root / "categorized").exists())

    def test_interrupted_download_resumes_without_downloading_successes_again(self):
        from run.garmin_sync import synchronize

        class Client:
            def __init__(self):
                self.downloads = []

            def get(self, path, params=None):
                if "activityTypes" in path:
                    return [dict(key="running")]
                return (
                    []
                    if params["start"]
                    else [
                        dict(
                            activityId=i,
                            startTimeLocal=f"2026-01-0{i} 12:00:00",
                            activityType=dict(typeKey="running"),
                        )
                        for i in (1, 2, 3)
                    ]
                )

            def request(self, path):
                aid = int(path.rsplit("/", 1)[1])
                self.downloads.append(aid)
                return bytes([aid])

        client = Client()

        def interrupt(**values):
            if values["stage"] == "Downloading activities":
                raise RuntimeError("Interrupted")

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("run.garmin_sync.time.sleep"),
            patch(
                "run.garmin_sync.fit_payload",
                side_effect=lambda raw: (raw, "run.fit", {}),
            ),
        ):
            root = Path(tmp)
            with self.assertRaises(RuntimeError):
                synchronize(root, client=client, notify=interrupt)
            self.assertEqual(len(list((root / "uncategorized").rglob("*.fit"))), 1)
            result = synchronize(root, client=client)
            self.assertEqual(result["existing"], 1)
            self.assertEqual(result["downloaded"], 2)
            self.assertEqual(client.downloads, [1, 2, 3])


if __name__ == "__main__":
    unittest.main()
