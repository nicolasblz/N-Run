import unittest
from datetime import date, timedelta

from run.effort_selection import eligible_intervals


class EffortSelectionTests(unittest.TestCase):
    def test_other_continuous_efforts_must_show_intensity(self):
        history = [
            dict(
                status="ok",
                category="easy/easy_run",
                date=f"2026-05-{d:02d}",
                measured_distance_m=6000,
                measured_s=2400,
                avg_heart_rate_bpm=150,
            )
            for d in (1, 3, 5)
        ]
        session = dict(status="ok", category="other", date="2026-05-14")
        hard = dict(role="steady", speed_mps=4.0, avg_heart_rate_bpm=190)
        easy = dict(role="steady", speed_mps=2.5, avg_heart_rate_bpm=150)
        self.assertEqual(eligible_intervals(session, [hard], history), [hard])
        self.assertEqual(eligible_intervals(session, [easy], history), [])
        self.assertEqual(eligible_intervals(session, [hard], []), [])

    def test_easy_reference_horizon_includes_day_60_and_excludes_day_61(self):
        day = date(2026, 5, 14)
        session = dict(status="ok", category="other", date=day.isoformat())
        hard = dict(role="steady", speed_mps=4, avg_heart_rate_bpm=190)
        history = [
            dict(
                status="ok",
                category="easy/easy_run",
                date=(day - timedelta(days=age)).isoformat(),
                measured_distance_m=6000,
                measured_s=2400,
                avg_heart_rate_bpm=150,
            )
            for age in (58, 59, 60)
        ]
        self.assertEqual(eligible_intervals(session, [hard], history), [hard])
        history[-1]["date"] = (day - timedelta(days=61)).isoformat()
        self.assertEqual(eligible_intervals(session, [hard], history), [])
