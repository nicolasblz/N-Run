import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch


class BootstrapTests(unittest.TestCase):
    def test_relocation_reinstalls_once_and_retries_failed_install(self):
        source = Path(__file__).resolve().parents[1] / "scripts/bootstrap.py"
        spec = importlib.util.spec_from_file_location("bootstrap", source)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as temp:
            first = Path(temp) / "first"
            (first / "scripts").mkdir(parents=True)
            python = first / ".venv" / ("Scripts/python.exe" if module.os.name == "nt" else "bin/python")
            python.parent.mkdir(parents=True)
            python.touch()
            (first / "pyproject.toml").write_text("requirements",encoding="utf-8")
            stamp = first / ".venv/run-install.txt"
            stamp.write_text("requirements",encoding="utf-8")
            with patch.object(module,"__file__",str(first / "scripts/bootstrap.py")), patch.object(module.subprocess,"run") as run:
                module.main()
                self.assertEqual(run.call_count,2)
                self.assertEqual(json.loads(stamp.read_text())["root"],str(first.resolve()))
                run.reset_mock()
                module.main()
                self.assertEqual(run.call_count,1)
            second = Path(temp) / "second"
            shutil.copytree(first,second)
            stamp = second / ".venv/run-install.txt"
            previous = stamp.read_text()
            with patch.object(module,"__file__",str(second / "scripts/bootstrap.py")), patch.object(module.subprocess,"run",side_effect=RuntimeError("install failed")):
                with self.assertRaises(RuntimeError):module.main()
            self.assertEqual(stamp.read_text(),previous)
            with patch.object(module,"__file__",str(second / "scripts/bootstrap.py")), patch.object(module.subprocess,"run") as run:
                module.main()
                self.assertEqual(run.call_count,2)
                self.assertEqual(json.loads(stamp.read_text())["root"],str(second.resolve()))
