from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import launch_run as launcher


class LauncherTests(unittest.TestCase):
    def test_existing_server_is_reused(self):
        with (
            patch.object(launcher, "available", return_value=True),
            patch.object(launcher.subprocess, "Popen") as start,
            patch.object(launcher.webbrowser, "open", return_value=True) as browser,
        ):
            launcher.launch(Path.cwd())
            start.assert_not_called()
            browser.assert_called_once_with(launcher.URL)

    def test_starts_only_server_and_waits_before_opening_browser(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(launcher, "available", side_effect=[False, False, True]),
            patch.object(launcher.time, "sleep"),
            patch.object(launcher.subprocess, "Popen") as start,
            patch.object(launcher.webbrowser, "open", return_value=True) as browser,
        ):
            start.return_value.poll.return_value = None
            root = Path(tmp)
            launcher.launch(root)
            command = start.call_args.args[0]
            self.assertEqual(command[1:5], ["-B", "-m", "run", "serve"])
            self.assertIn(str(root), command)
            browser.assert_called_once_with(launcher.URL)

    def test_startup_failure_does_not_open_browser(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(launcher, "available", return_value=False),
            patch.object(launcher.subprocess, "Popen") as start,
            patch.object(launcher.webbrowser, "open") as browser,
        ):
            start.return_value.poll.return_value = 1
            with self.assertRaisesRegex(RuntimeError, "could not start"):
                launcher.launch(Path(tmp))
            browser.assert_not_called()


if __name__ == "__main__":
    unittest.main()
