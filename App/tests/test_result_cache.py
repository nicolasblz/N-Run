from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import Mock, patch

from run.result_cache import cached_result, signature


class ResultCacheTests(unittest.TestCase):
    def test_reuse_invalidation_and_corruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cache.json"
            build = Mock(return_value={"values": [1, 2]})
            self.assertEqual(cached_result(path, "a", build), build.return_value)
            self.assertEqual(cached_result(path, "a", build), build.return_value)
            self.assertEqual(build.call_count, 1)
            cached_result(path, "b", build)
            self.assertEqual(build.call_count, 2)
            saved = json.loads(path.read_text())
            saved["value"]["values"] = [999]
            path.write_text(json.dumps(saved))
            cached_result(path, "b", build)
            self.assertEqual(build.call_count, 3)
            with patch("run.result_cache.source_version", return_value="changed"):
                cached_result(path, "b", build)
            self.assertEqual(build.call_count, 4)

    def test_post_build_key_and_expiry(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cache.json"
            key = [1]
            def build():
                key[0] = 2
                return [42]
            cached_result(path, lambda: key, build)
            unused = Mock(side_effect=AssertionError("cache should be used"))
            self.assertEqual(cached_result(path, lambda: key, unused), [42])
            self.assertEqual(cached_result(path, lambda: key, lambda: [43], max_age=0), [43])

    def test_file_changes_invalidate_verified_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "source"
            path.write_text("first")
            before = signature(path)
            path.write_text("changed")
            self.assertNotEqual(before, signature(path))

    def test_failed_build_never_replaces_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cache.json"
            cached_result(path, "a", lambda: 10)
            original = path.read_bytes()
            with self.assertRaises(ValueError):
                cached_result(path, "b", Mock(side_effect=ValueError("invalid data")))
            self.assertEqual(path.read_bytes(), original)

    def test_update_extends_verified_values_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cache.json"
            build = Mock(return_value=[1])
            self.assertEqual(cached_result(path, "a", build, update=lambda rows: rows + [2]), [1])
            self.assertEqual(cached_result(path, "a", build, update=lambda rows: rows + [2]), [1, 2])
            self.assertEqual(build.call_count, 1)
            self.assertEqual(cached_result(path, "b", build, update=lambda rows: rows + [2]), [1])
            self.assertEqual(build.call_count, 2)
            original = path.read_bytes()
            update = Mock(side_effect=ValueError("failed update"))
            with self.assertRaises(ValueError):
                cached_result(path, "b", build, update=update)
            update.assert_called_once()
            self.assertEqual(path.read_bytes(), original)

    def test_analytics_reuse_across_instances_and_invalidation(self):
        from run.analysis import Analytics
        with tempfile.TemporaryDirectory() as tmp:
            def instance(generation="a"):
                result = Analytics.__new__(Analytics)
                result.directory = Path(tmp) / "data"
                result.generation = generation
                result.table_hashes = {"sessions": "hash"}
                result.event_efforts = {}
                return result
            build = Mock(return_value={"scores": {"one": 42}})
            first = instance()._cached_analysis("test", build)
            self.assertEqual(instance()._cached_analysis("test", build), first)
            self.assertEqual(build.call_count, 1)
            instance("b")._cached_analysis("test", build)
            self.assertEqual(build.call_count, 2)
            changed = instance("b")
            changed.event_efforts = {"event": {"distance_m": 10000}}
            changed._cached_analysis("test", build)
            self.assertEqual(build.call_count, 3)
