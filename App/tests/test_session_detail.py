import unittest
import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from run.session_detail import (
    extract,
    recorded_summary,
    load,
    group_laps,
    enrich_intervals,
)
from run.tables import METRICS


class SessionDetailTests(unittest.TestCase):
    def test_lap_groups_use_steps_and_do_not_cross_recoveries(self):
        laps = []
        for i, (step, role, seconds, hr) in enumerate(
            [
                (0, "warmup", 60, 140),
                (0, "warmup", 60, 150),
                (1, "active", 240, 180),
                (1, "active", 120, 192),
                (2, "recovery", 120, 160),
                (1, "active", 240, 190),
                (1, "active", 240, 194),
            ]
        ):
            start = laps[-1]["end_s"] if laps else 0
            laps.append(
                dict(
                    lap_number=i + 1,
                    step_index=step,
                    intensity=role,
                    start_s=start,
                    end_s=start + seconds,
                    duration_s=seconds,
                    distance_m=seconds * 3,
                    avg_heart_rate_bpm=hr,
                    max_heart_rate_bpm=hr + 2,
                    ascent_m=1,
                    descent_m=2,
                )
            )
        steps = {
            0: dict(intensity="warmup"),
            1: dict(intensity="active"),
            2: dict(intensity="recovery"),
        }
        groups = group_laps(laps, steps)
        self.assertEqual([g["lap_number"] for g in groups], [1, 2, 3, 5, 6])
        self.assertEqual(groups[2]["duration_s"], 360)
        self.assertEqual(groups[2]["avg_heart_rate_bpm"], 184)
        self.assertEqual(groups[2]["max_heart_rate_bpm"], 194)
        self.assertEqual(groups[2]["ascent_m"], 2)
        self.assertEqual(groups[2]["descent_m"], 4)
        self.assertEqual(groups[2]["pace_s_per_km"], 1000 / 3)
        self.assertEqual(len(group_laps(laps, {})), 7)

    def test_detected_elevation_uses_continuous_profiles(self):
        points = self.points()
        rows = enrich_intervals(points, [dict(start_s=0, end_s=6)])
        self.assertEqual(rows[0]["ascent_m"], 0)
        self.assertEqual(rows[0]["descent_m"], 0)
        for point in points:
            point["altitude_m"] = None
        self.assertIsNone(
            enrich_intervals(points, [dict(start_s=0, end_s=6)])[0]["ascent_m"]
        )

    def test_cache_reuses_decoding_and_invalidates_changed_fit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".run").mkdir()
            (root / "uncategorized/run").mkdir(parents=True)
            source = root / "uncategorized/run/a.fit"
            source.write_bytes(b"first")
            (root / ".run/garmin-sync.json").write_text(
                json.dumps({"activities": {"1": {"file": "run/a.fit"}}})
            )
            with patch("run.session_detail.Decoder") as decoder:
                decoder.return_value.read.return_value = ({}, [])
                first = load(root, "run", self.points())
                self.assertEqual(load(root, "run", self.points()), first)
                self.assertEqual(decoder.call_count, 1)
                source.write_bytes(b"second")
                load(root, "run", self.points())
                self.assertEqual(decoder.call_count, 2)

    def points(self):
        return [
            dict(
                {k: None for k in METRICS},
                elapsed_s=t,
                chain_id=chain,
                valid_duration_s=1,
                distance_increment_m=3,
                heart_rate_bpm=hr,
                cadence_spm=180,
                altitude_m=10,
            )
            for t, chain, hr in [(1, 0, 100), (2, 0, 120), (5, 1, 160), (6, 1, 180)]
        ]

    def test_recorded_units_and_precedence(self):
        result = recorded_summary(
            dict(
                avg_cadence=88,
                avg_fractional_cadence=0.5,
                avg_step_length=1004.3,
                avg_vertical_oscillation=82.4,
                total_ascent=0,
                total_timer_time=300,
                total_distance=1000,
            ),
            dict(avg_cadence_spm=170, ascent_m=10),
        )
        self.assertEqual(result["avg_cadence_spm"], 177)
        self.assertAlmostEqual(result["avg_step_length_m"], 1.0043)
        self.assertEqual(result["avg_vertical_oscillation_mm"], 82.4)
        self.assertEqual(result["ascent_m"], 0)
        self.assertEqual(result["pace_s_per_km"], 300)

    def test_lap_boundaries_pauses_and_missing_fields(self):
        origin = datetime(2026, 1, 1, tzinfo=timezone.utc)
        messages = dict(
            session_mesgs=[dict(start_time=origin)],
            lap_mesgs=[
                dict(start_time=origin, total_elapsed_time=2),
                dict(start_time=origin + timedelta(seconds=2), total_elapsed_time=4),
            ],
        )
        result = extract(messages, self.points())
        first, second = result["recorded_laps"]
        self.assertEqual([first["duration_s"], second["duration_s"]], [2, 2])
        self.assertEqual([first["distance_m"], second["distance_m"]], [6, 6])
        self.assertEqual(
            [first["max_heart_rate_bpm"], second["max_heart_rate_bpm"]], [120, 180]
        )
        self.assertEqual(second["avg_heart_rate_bpm"], 170)
        self.assertIsNone(second["avg_step_length_m"])
        self.assertEqual(result["recorded_summary"]["duration_s"], 4)

    def test_fractional_boundaries_time_weighting(self):
        origin = datetime(2026, 1, 1, tzinfo=timezone.utc)
        messages = dict(
            session_mesgs=[dict(start_time=origin)],
            lap_mesgs=[
                dict(start_time=origin + timedelta(seconds=0.5), total_elapsed_time=1)
            ],
        )
        lap = extract(messages, self.points())["recorded_laps"][0]
        self.assertEqual(lap["avg_heart_rate_bpm"], 110)
        self.assertEqual(lap["distance_m"], 3)

    def test_no_laps_or_samples(self):
        result = extract({}, [])
        self.assertEqual(result["recorded_laps"], [])
        self.assertIsNone(result["recorded_summary"]["pace_s_per_km"])


if __name__ == "__main__":
    unittest.main()
