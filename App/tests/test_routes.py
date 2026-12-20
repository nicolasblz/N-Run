import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from run.routes import SCALE, extract, simplify, geometry, batch


class RouteTests(unittest.TestCase):
    def record(self, second, lat=50, lon=3):
        return dict(
            timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc)
            + timedelta(seconds=second),
            position_lat=lat / SCALE,
            position_long=lon / SCALE,
        )

    def test_coordinates_gaps_missing_and_spike(self):
        records = [
            self.record(0),
            self.record(1, 50.00001),
            dict(timestamp=self.record(2)["timestamp"]),
            self.record(3, 50.00003),
            self.record(4, 0, 0),
            self.record(5, 60, 8),
            self.record(6, 50.00006),
            self.record(7, 50.00007),
            self.record(30, 50.0001),
            self.record(31, 50.00011),
        ]
        result = extract(dict(record_mesgs=records))
        self.assertEqual(result[0], [[50, 3], [50.00001, 3], [50.00003, 3]])
        self.assertEqual(result[-1], [[50.0001, 3], [50.00011, 3]])
        self.assertTrue(all(p[0] < 51 for s in result for p in s))
        self.assertEqual(extract({}), [])

    def test_timer_pause_splits_even_with_no_record_during_pause(self):
        stop = self.record(2)["timestamp"]
        rows = [self.record(i, 50 + i * 0.00001) for i in (0, 1, 4, 5)]
        result = extract(
            dict(
                record_mesgs=rows,
                event_mesgs=[
                    dict(event="timer", event_type="stop_all", timestamp=stop),
                    dict(
                        event="timer",
                        event_type="start",
                        timestamp=stop + timedelta(seconds=1),
                    ),
                ],
            )
        )
        self.assertEqual(len(result), 2)

    def test_simplification_keeps_loop_and_turnaround(self):
        loop = [[50, 3], [50, 3.001], [50.001, 3.001], [50.001, 3], [50, 3]]
        self.assertEqual(simplify(loop, 3), loop)
        line = [[50 + i * 0.00001, 3] for i in range(100)]
        self.assertEqual(simplify(line, 3), [line[0], line[-1]])

    def test_cache_is_geometry_only_and_invalidates_on_source_change(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "uncategorized/a/run.fit"
            source.parent.mkdir(parents=True)
            source.write_bytes(b"one")
            decoded = dict(record_mesgs=[self.record(0), self.record(1, 50.00001)])
            with patch("run.routes.Decoder") as decoder:
                decoder.return_value.read.return_value = (decoded, [])
                # The SDK stream only wraps bytes; decoding is mocked.
                key, value = geometry(root, dict(file="a/run.fit", title="first"))
                self.assertEqual(
                    geometry(root, dict(file="a/run.fit", title="changed"))[0], key
                )
                self.assertEqual(decoder.return_value.read.call_count, 1)
                source.write_bytes(b"two")
                self.assertNotEqual(geometry(root, dict(file="a/run.fit"))[0], key)
                self.assertEqual(batch(root, [key])[key], value["overview"])
            with self.assertRaises(ValueError):
                batch(root, ["../escape"])
