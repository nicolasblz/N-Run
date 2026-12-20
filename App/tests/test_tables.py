import json
import tempfile
import unittest
from hashlib import sha256
from collections import defaultdict
from pathlib import Path
from run.tables import Track, METRICS, load_table
from run.export_data import sample_rows, interval_rows, export
from run.analysis import Analytics
from datetime import datetime, timezone, timedelta


def points(speed=3, seconds=600, dt=1):
    rows = []
    for i in range(dt, seconds + 1, dt):
        row = {k: None for k in METRICS}
        row.update(
            session_id="test",
            elapsed_s=i,
            distance_m=i * speed,
            speed_mps=speed,
            valid_duration_s=dt,
            distance_increment_m=dt * speed,
            heart_rate_bpm=150,
            altitude_m=20,
            chain_id=0,
        )
        rows.append(row)
    return rows


class TableTests(unittest.TestCase):
    def test_weighted_summary_and_interpolation(self):
        p = points(seconds=12, dt=3)
        p[0]["heart_rate_bpm"] = 120
        t = Track(p)
        r = t.detail(1, 8)
        self.assertAlmostEqual(r["distance_m"], 21)
        self.assertAlmostEqual(r["avg_heart_rate_bpm"], (2 * 120 + 5 * 150) / 7)

    def test_missing_measurement_not_zero(self):
        p = points(seconds=4)
        p[0]["heart_rate_bpm"] = None
        r = Track(p).detail(0, 4)
        self.assertEqual(r["avg_heart_rate_bpm"], 150)
        self.assertEqual(r["hr_coverage"], 0.75)

    def test_best_time_and_distance(self):
        t = Track(points())
        self.assertAlmostEqual(t.best("time", 30)["distance_m"], 90)
        self.assertAlmostEqual(t.best("distance", 400)["duration_s"], 400 / 3)
        self.assertIsNone(t.best("distance", 2000))

    def test_fastest_passage_not_lap_boundary(self):
        p = points(seconds=100)
        for r in p[20:60]:
            r["distance_increment_m"] = 5
        t = Track(p)
        best = t.best("time", 30)
        self.assertAlmostEqual(best["distance_m"], 150)
        self.assertGreaterEqual(best["start_s"], 20)

    def test_distance_effort_ends_before_stationary_plateau(self):
        p = points(speed=10, seconds=50)
        for r in p[40:]:
            r["distance_increment_m"] = 0
        self.assertAlmostEqual(Track(p).best("distance", 400)["duration_s"], 40)

    def test_interval_partition(self):
        t = Track(points())
        desc = {"pattern": {"efforts": [{"start": 100, "end": 130}], "gaps": []}}
        rows = interval_rows(
            "test",
            [t],
            desc,
            {"session_mesgs": [{"start_time": datetime.now(timezone.utc)}]},
        )
        self.assertEqual([r["role"] for r in rows], ["warm_up", "work", "cool_down"])
        self.assertEqual(sum(r["duration_s"] for r in rows), 600)
        self.assertAlmostEqual(sum(r["distance_m"] for r in rows), 1800)

    def test_pause_between_records_not_bridged(self):
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        messages = {
            "session_mesgs": [
                {"sport": "running", "start_time": start, "total_timer_time": 3}
            ],
            "record_mesgs": [
                {"timestamp": start + timedelta(seconds=i), "distance": i * 3}
                for i in range(6)
            ],
            "event_mesgs": [
                {
                    "timestamp": start + timedelta(seconds=2.5),
                    "event": "timer",
                    "event_type": "stop",
                },
                {
                    "timestamp": start + timedelta(seconds=4),
                    "event": "timer",
                    "event_type": "start",
                },
            ],
        }
        rows, tracks, _ = sample_rows(messages, "test")
        self.assertEqual(len(tracks), 2)
        self.assertTrue(all(not (t.times[0] < 2.5 < t.times[-1]) for t in tracks))

    def test_unknown_schema_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "sessions.csv").write_text("other\n1\n")
            with self.assertRaises(ValueError):
                load_table(d, "sessions")

    def test_real_inventory_conservation_and_links(self):
        if not Path("data/sessions.csv").exists():
            self.skipTest("Export not present")
        a = Analytics(Path("data"))
        ids = {s["session_id"] for s in a.sessions}
        if not ids:
            self.skipTest("Private FIT corpus unavailable")
        self.assertEqual(len(ids), len(list(Path("uncategorized").rglob("*.fit"))))
        totals = defaultdict(lambda: [0, 0])
        previous = {}
        for r in a.intervals:
            self.assertIn(r["session_id"], ids)
            key = (r["session_id"], r["chain_id"])
            self.assertGreaterEqual(r["start_s"], previous.get(key, -1))
            previous[key] = r["end_s"]
            totals[r["session_id"]][0] += r["duration_s"]
            totals[r["session_id"]][1] += r["distance_m"]
        for s in a.sessions:
            self.assertAlmostEqual(
                totals[s["session_id"]][0], s["measured_s"], places=5
            )
            self.assertAlmostEqual(
                totals[s["session_id"]][1], s["measured_distance_m"], places=3
            )
        for r in a.windows + a.efforts:
            self.assertIn(r["session_id"], ids)
        from run.hr_windows import recovery_exclusions, exclusion_reason
        from run.progress_settings import SETTINGS

        phases = defaultdict(list)
        for interval in a.intervals:
            phases[interval["session_id"]].append(interval)
        rules = {
            sid: recovery_exclusions(rows, SETTINGS.post_effort_delay_s)
            for sid, rows in phases.items()
        }
        for window in a.windows:
            self.assertIsNone(
                exclusion_reason(
                    window["context_start_s"],
                    window["end_s"],
                    rules[window["session_id"]],
                )
            )
        manifest = json.loads(
            Path("categorized/manifest.json").read_text(encoding="utf-8")
        )
        for r in manifest["activities"]:
            original = Path("uncategorized", r["source"]).read_bytes()
            self.assertEqual(sha256(original).hexdigest(), r["source_sha256"])
            self.assertEqual(
                original, Path("categorized", r["destination"]).read_bytes()
            )

    def test_export_is_reproducible(self):
        if not Path("descriptions/manifest.json").exists():
            self.skipTest("Real fixture unavailable")
        descriptions = json.loads(
            Path("descriptions/manifest.json").read_text(encoding="utf-8")
        )
        classification = json.loads(
            Path("categorized/manifest.json").read_text(encoding="utf-8")
        )
        d = descriptions["activities"][0]
        c = next(
            r for r in classification["activities"] if r["source"] == d["identity"]
        )
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            path = root / "uncategorized" / d["identity"]
            path.parent.mkdir(parents=True)
            path.write_bytes(Path("uncategorized", d["identity"]).read_bytes())
            for directory, row in [("descriptions", d), ("categorized", c)]:
                (root / directory).mkdir()
                (root / directory / "manifest.json").write_text(
                    json.dumps({"activities": [row]}), encoding="utf-8"
                )
            first = export(root)
            files = {p.name: p.read_bytes() for p in (root / "data").iterdir()}
            second = export(root)
            self.assertEqual(first, second)
            self.assertEqual(
                files, {p.name: p.read_bytes() for p in (root / "data").iterdir()}
            )
