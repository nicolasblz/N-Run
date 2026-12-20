import unittest
from run.cardiac_drift import calculate, matched_drift, compatibility, DEFAULTS


class CardiacDriftTests(unittest.TestCase):
    def window(self, start, hr=150, speed=3, **kwargs):
        return dict(
            start_s=start,
            end_s=start + 20,
            duration_s=20,
            chain_id=1,
            speed_mps=speed,
            avg_heart_rate_bpm=hr,
            **kwargs,
        )

    def test_one_minute_support_without_reuse(self):
        early = [self.window(t) for t in (300, 320, 340)]
        late = [self.window(t, 160) for t in (600, 620, 640)]
        self.assertAlmostEqual(matched_drift(early, late)["percent"], 6.25)
        self.assertIsNone(matched_drift(early * 5, late[:2]))
        self.assertIsNone(matched_drift(early, [dict(w, speed_mps=4) for w in late]))
        self.assertEqual(matched_drift(early * 5, late)["matched_duration_s"], 60)

    def test_reuses_hr_eligibility_without_altitude_or_context(self):
        windows = [self.window(t, 150 if t < 600 else 160) for t in range(300, 900, 20)]
        result = calculate(
            dict(status="ok", category="easy/easy_run"),
            windows,
            [dict(elapsed_s=900, timer_active=1)],
            [],
        )
        self.assertAlmostEqual(result["percent"], 6.25)
        self.assertEqual(result["matched_duration_s"], 300)

    def test_two_series_split_at_work_midpoint_and_skip_first_short_rep(self):
        work = []
        windows = []
        for series in range(2):
            for rep in range(8):
                start = 600 + series * 900 + rep * 60
                work.append(
                    dict(
                        role="work",
                        start_s=start,
                        end_s=start + 30,
                        series_index=series + 1,
                        chain_id=1,
                    )
                )
                windows.append(
                    self.window(start, 150 if series == 0 or rep == 0 else 160)
                )
        result = calculate(
            dict(status="ok", category="speed"),
            windows,
            [dict(elapsed_s=2100, timer_active=1)],
            work,
        )
        self.assertAlmostEqual(result["percent"], 6.25)
        self.assertEqual(result["matched_duration_s"], 140)

    def test_three_long_blocks_split_middle_block_and_settle_each_rep(self):
        work = [
            dict(role="work", start_s=t, end_s=t + 600, chain_id=1, series_index=1)
            for t in (600, 1500, 2400)
        ]
        windows = [
            self.window(t, 100 if t - b["start_s"] < 60 else 150)
            for b in work
            for t in range(b["start_s"], b["end_s"], 20)
        ]
        result = calculate(
            dict(status="ok", category="threshold"),
            windows,
            [dict(elapsed_s=3100, timer_active=1)],
            work,
        )
        self.assertAlmostEqual(result["percent"], 0)
        self.assertEqual(result["matched_duration_s"], 560)

    def test_soft_position_and_recovery_with_duration_cutoff(self):
        a = self.window(
            300,
            repetition=dict(
                duration_s=300, offset_s=60, recovery_s=60, series_position=1
            ),
        )
        b = self.window(
            900,
            repetition=dict(
                duration_s=350, offset_s=79, recovery_s=120, series_position=2
            ),
        )
        self.assertGreater(compatibility(a, b, DEFAULTS), 0)
        b["repetition"]["offset_s"] = 81
        self.assertEqual(compatibility(a, b, DEFAULTS), 0)
        b["repetition"].update(offset_s=60, duration_s=400)
        self.assertEqual(compatibility(a, b, DEFAULTS), 0)

    def test_midpoint_uses_remaining_hr_windows_after_all_exclusions(self):
        from unittest.mock import patch

        work = [
            dict(
                role="work",
                start_s=600 + i * 120,
                end_s=660 + i * 120,
                chain_id=1,
                series_index=1,
            )
            for i in range(10)
        ]
        windows = [
            self.window(b["start_s"] + offset) for b in work for offset in (0, 20)
        ]
        with patch("run.cardiac_drift.matched_drift", return_value=None) as match:
            calculate(
                dict(status="ok", category="speed"),
                windows,
                [dict(elapsed_s=2000, timer_active=1)],
                work,
            )
        early, late, _ = match.call_args.args
        self.assertEqual(len(early), 9)
        self.assertEqual(len(late), 9)
        self.assertEqual(early[-1]["start_s"], work[5]["start_s"])
        self.assertEqual(late[0]["start_s"], work[5]["start_s"] + 20)
        # Missing HR windows also move the midpoint.
        with patch("run.cardiac_drift.matched_drift", return_value=None) as match:
            calculate(
                dict(status="ok", category="speed"),
                windows[:-4],
                [dict(elapsed_s=2000, timer_active=1)],
                work,
            )
        early, late, _ = match.call_args.args
        self.assertEqual(len(early), 7)
        self.assertEqual(len(late), 7)

    def test_continuous_race_uses_steady_effort(self):
        windows = [self.window(t, 150 if t < 600 else 160) for t in range(300, 900, 20)]
        race = dict(status="ok", category="performance/race")
        intervals = [dict(role="steady", start_s=0, end_s=900, chain_id=1)]
        result = calculate(
            race, windows, [dict(elapsed_s=900, timer_active=1)], intervals
        )
        self.assertAlmostEqual(result["percent"], 6.25)
        self.assertEqual(result["matched_duration_s"], 300)

    def test_single_work_effort_excludes_warmup_cooldown_and_settles(self):
        work = [dict(role="work", start_s=600, end_s=1200, chain_id=1)]
        windows = [
            self.window(t, 100 if t < 660 or t >= 1200 else 150)
            for t in range(300, 1500, 20)
        ]
        result = calculate(
            dict(status="ok", category="threshold"),
            windows,
            [dict(elapsed_s=1500, timer_active=1)],
            work,
        )
        self.assertAlmostEqual(result["percent"], 0)
        self.assertEqual(result["matched_duration_s"], 260)
        race = calculate(
            dict(status="ok", category="performance/test"),
            windows,
            [dict(elapsed_s=1500, timer_active=1)],
            work,
        )
        self.assertEqual(result, race)

    def test_matched_percentage_excludes_warmup_but_counts_missing_hr_windows(self):
        windows = [self.window(t) for t in range(300, 900, 20)]
        session = dict(
            status="ok", category="easy/easy_run", timer_s=1200, elapsed_s=1200
        )
        result = calculate(session, windows, [dict(elapsed_s=1200, timer_active=1)], [])
        self.assertEqual(result["matched_duration_s"], 300)
        self.assertAlmostEqual(result["session_coverage"], 2 / 3)
        self.assertEqual(result["coverage"], 1)

    def test_fraction_denominator_is_reps_two_to_ten_without_recoveries(self):
        work = [
            dict(
                role="work",
                start_s=600 + i * 120,
                end_s=680 + i * 120,
                chain_id=1,
                series_index=1,
            )
            for i in range(10)
        ]
        windows = [
            self.window(b["start_s"] + offset) for b in work for offset in (0, 20)
        ]
        result = calculate(
            dict(status="ok", category="speed"),
            windows,
            [dict(elapsed_s=2000, timer_active=1)],
            work,
        )
        self.assertEqual(result["reference_duration_s"], 9 * 80)
        self.assertEqual(result["matched_duration_s"], 180)
        self.assertEqual(result["session_coverage"], 0.5)
