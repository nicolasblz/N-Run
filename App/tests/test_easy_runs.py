import unittest
from run.easy_runs import steady_windows
from run.session_labels import canonical_label
from run.hr_score import session_bands
from run.export_data import interval_rows
from run.tables import Track
from datetime import datetime, timezone


class EasyRunTests(unittest.TestCase):
    def test_easy_titles_are_whole_run_and_activation_keeps_structure(self):
        desc = dict(structure_label="2 x 20 s @ 4:33/km")
        for category in ("easy/easy_run", "easy/base", "easy/warm_up"):
            self.assertEqual(
                canonical_label(desc, category, 4000, 1560), "26 min @ 6:30/km"
            )
        for category in ("easy/activation", "speed"):
            self.assertEqual(
                canonical_label(desc, category, 4000, 1560), desc["structure_label"]
            )

    def test_easy_windows_remove_only_incidental_fast_passages(self):
        windows = [
            dict(
                session_id="s",
                chain_id=0,
                start_s=i * 20,
                end_s=(i + 1) * 20,
                duration_s=20,
                distance_m=20000 / pace,
                avg_heart_rate_bpm=140,
            )
            for i, pace in enumerate((400, 410, 390, 400, 255))
        ]
        kept = steady_windows(windows)
        self.assertEqual(len(kept), 4)
        self.assertEqual(steady_windows([]), [])
        self.assertNotIn("255", session_bands("easy/easy_run", [], windows))
        self.assertIn("255", session_bands("easy/activation", [], windows))

    def test_easy_detected_intervals_are_continuous_but_speed_is_preserved(self):
        track = Track(
            [
                dict(
                    elapsed_s=t,
                    valid_duration_s=1,
                    distance_increment_m=3,
                    chain_id=0,
                    speed_mps=3,
                )
                for t in range(1, 121)
            ]
        )
        desc = dict(pattern=dict(efforts=[dict(start=40, end=60)], gaps=[]))
        messages = dict(
            session_mesgs=[dict(start_time=datetime(2026, 1, 1, tzinfo=timezone.utc))]
        )
        easy = interval_rows("s", [track], desc, messages, category="easy/easy_run")
        self.assertEqual(
            [(r["role"], r["duration_s"]) for r in easy], [("steady", 120)]
        )
        self.assertTrue(
            any(
                r["role"] == "work"
                for r in interval_rows("s", [track], desc, messages, category="speed")
            )
        )
