import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch, Mock

from run.config import load_config, read_key, bind_credentials, workspace_id
from run.fingerprints import source_hash
from run.sync_jobs import process, SyncJobs
from run.export_data import initialize_empty
from run.analysis import Analytics


class PortabilityTests(unittest.TestCase):
    def test_windows_utf8_files_with_bom(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            user = root / "user"
            user.mkdir()
            (user / "config.json").write_text('{"timezone":"Pacific/Auckland"}', encoding="utf-8-sig")
            (user / "garmin-api-key.txt").write_text("example-only\n", encoding="utf-8-sig")
            self.assertEqual(load_config(root).timezone, "Pacific/Auckland")
            self.assertEqual(read_key(root), "example-only")

    def test_clean_workspace_and_configuration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(load_config(root).timezone, "UTC")
            initialize_empty(root)
            self.assertEqual(Analytics(root / "data").dashboard()["sessions"], [])
            self.assertEqual(process(root)["processed"], 0)
            with self.assertRaisesRegex(ValueError, "Add your Garmin"):
                read_key(root)
            (root / "user").mkdir()
            (root / "user/config.json").write_text(
                json.dumps(dict(timezone="America/New_York", port=9876))
            )
            self.assertEqual(load_config(root).port, 9876)
            (root / "user/config.json").write_text('{"timezone":"Unknown/Zone"}')
            with self.assertRaisesRegex(ValueError, "timezone"):
                load_config(root)

    def test_key_binding_refuses_mixed_history_without_exposing_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bind_credentials(root, "first-secret")
            path = root / "uncategorized/test/run.fit"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"test")
            bind_credentials(root, "first-secret")
            with self.assertRaisesRegex(ValueError, "separate Run folder") as error:
                bind_credentials(root, "other-secret")
            self.assertNotIn("secret", str(error.exception))
            self.assertNotIn("secret", (root / ".run/account.json").read_text())
            self.assertNotEqual(workspace_id(root), workspace_id(root / "other"))

    def test_cache_dependencies_exclude_server_and_include_algorithm_changes(self):
        import run.fingerprints as fingerprints

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for p in Path(fingerprints.__file__).parent.glob("*.py"):
                shutil.copyfile(p, directory / p.name)
            before = {
                stage: source_hash(stage, directory) for stage in fingerprints.STAGES
            }
            with (directory / "web.py").open("a") as stream:
                stream.write("\n# UI server changed\n")
            self.assertEqual(
                before, {stage: source_hash(stage, directory) for stage in before}
            )
            with (directory / "classification.py").open("a") as stream:
                stream.write("\n# Classification changed\n")
            self.assertEqual(
                before["description"], source_hash("description", directory)
            )
            self.assertNotEqual(
                before["classification"], source_hash("classification", directory)
            )

    def test_missing_credentials_produce_actionable_sync_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch(
                "run.garmin_sync.urlopen",
                side_effect=AssertionError(
                    "Missing key must not make a network request"
                ),
            ):
                with self.assertRaises(ValueError):
                    SyncJobs(root).execute("sync-activities")
            state = SyncJobs(root).status()
            self.assertIn("garmin-api-key.txt", state["error"])

    def test_launcher_rejects_other_workspace_and_outdated_server(self):
        from scripts import launch_run

        def response(data):
            result = Mock()
            result.__enter__ = Mock(return_value=result)
            result.__exit__ = Mock(return_value=False)
            result.read.return_value = data
            return result

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for identity in (
                {"workspace": "other", "version": "old"},
                {"workspace": workspace_id(root), "version": "old"},
            ):
                opener = Mock()
                opener.open.side_effect = [
                    response(b'{"sync_api_version":1}'),
                    response(b"<title>N-Run</title>"),
                    response(json.dumps(identity).encode()),
                ]
                with patch.object(launch_run, "build_opener", return_value=opener):
                    with self.assertRaises(RuntimeError):
                        launch_run.available(root)


if __name__ == "__main__":
    unittest.main()
