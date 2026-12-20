import json
import tempfile
import unittest
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch

from run.analysis import Analytics
from run.checksums import file_sha256
from run.export_data import initialize_empty
from run.web import sample_index, serve


class ReviewTests(unittest.TestCase):
    def test_streaming_checksum_matches_whole_file(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "data.csv"
            for payload in (b"", bytes(range(256)) * 4097):
                path.write_bytes(payload)
                self.assertEqual(file_sha256(path), sha256(payload).hexdigest())

    def test_sample_index_preserves_exact_byte_ranges(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "samples.csv"
            header = b"session_id,title\r\n"
            a = "a,cour\u00e9\r\na,two\r\n".encode()
            b = b"b,last\n"
            path.write_bytes(header + a + b)
            offsets, actual_header = sample_index(path)
            self.assertEqual(actual_header, header)
            for sid, expected in (("a", a), ("b", b)):
                start, end = offsets[sid]
                self.assertEqual(path.read_bytes()[start:end], expected)

    def test_analytics_reuses_only_unchanged_windows(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            initialize_empty(root)
            directory = root / "data"
            previous = Analytics(directory)
            previous.windows = [dict(marker=True)]
            current = Analytics(directory, previous=previous)
            self.assertIs(current.windows, previous.windows)
            self.assertEqual(
                current.performance_scores,
                dict(performance_scores={}, performance_progress_scores={}),
            )
            path = directory / "manifest.json"
            manifest = json.loads(path.read_bytes())
            manifest["hashes"]["hr_windows"] = "changed"
            path.write_text(json.dumps(manifest), encoding="utf-8")
            self.assertIsNone(Analytics(directory, previous=previous)._windows)

    def test_refresh_rereads_manifest_under_lock_and_reuses_sample_index(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            initialize_empty(root)
            path = root / "data/manifest.json"
            captured = []

            def server(address, handler):
                captured.append(handler)
                return Mock()

            with (
                patch("run.web.ThreadingHTTPServer", side_effect=server),
                patch("run.web.SyncJobs"),
                patch("run.web.sample_index", wraps=sample_index) as index,
            ):
                serve(root)
                handler = object.__new__(captured[0])
                handler.headers = {"Host": "127.0.0.1:8765"}
                handler.path = "/api/dashboard"
                handler.send = Mock()
                manifest = json.loads(path.read_bytes())
                manifest["generation"] = "next"
                path.write_text(json.dumps(manifest), encoding="utf-8")

                @contextmanager
                def publication(*args, **kwargs):
                    # A new publication lands between the optimistic read and lock.
                    manifest["generation"] = "latest"
                    manifest["hashes"]["sessions"] = "invalid"
                    path.write_text(json.dumps(manifest), encoding="utf-8")
                    yield

                with patch("run.web.publication_lock", side_effect=publication):
                    handler.do_GET()
                self.assertEqual(handler.send.call_args.args[1], 503)
                manifest["hashes"]["sessions"] = file_sha256(root / "data/sessions.csv")
                path.write_text(json.dumps(manifest), encoding="utf-8")
                handler.do_GET()
                self.assertEqual(index.call_count, 1)
                self.assertEqual(handler.send.call_args.args[0]["sessions"], [])
