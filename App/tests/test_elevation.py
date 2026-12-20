from dataclasses import replace
import unittest

from run.elevation import ElevationProfile
from run.hr_windows import continuous_tracks, extract_windows
from run.progress_settings import SETTINGS, ProgressSettings


def samples(altitude, *, dt=1):
    return [
        dict(
            elapsed_s=t,
            valid_duration_s=dt,
            distance_increment_m=3 * dt,
            altitude_m=altitude(t),
            heart_rate_bpm=160,
            timer_active=1,
            chain_id=0,
        )
        for t in range(dt, 341, dt)
    ]


class ElevationTests(unittest.TestCase):
    def test_constant_grades_and_exact_limit(self):
        for sign in (-1, 1):
            for grade, accepted in ((0.015, True), (0.02, False)):
                points = samples(lambda t: 100 + sign * grade * 3 * t)
                windows = list(extract_windows("s", "2026-01-01", points))
                self.assertEqual(bool(windows), accepted)
                if accepted:
                    w = windows[0]
                    self.assertAlmostEqual(w["ascent_m"] + w["descent_m"], 0.9)
                    self.assertAlmostEqual(w["grade"], sign * grade)

    def test_up_and_down_do_not_cancel(self):
        points = samples(lambda t: 100 + max(0, 10 - abs(t - 310)) * 0.3)
        track = next(continuous_tracks(points))
        up, down = ElevationProfile(track, 5).totals(300, 320)
        self.assertGreater(up, 0.9)
        self.assertGreater(down, 0.9)
        self.assertNotIn(300, [w["start_s"] for w in extract_windows("s", "d", points)])

    def test_small_altitude_oscillations_are_smoothed(self):
        points = samples(lambda t: 100 + (0.2 if t % 2 else -0.2))
        windows = list(extract_windows("s", "d", points))
        self.assertTrue(windows)
        self.assertLessEqual(windows[0]["ascent_ratio"], 0.015)
        self.assertLessEqual(windows[0]["descent_ratio"], 0.015)

    def test_time_weighting_and_prefix_additivity(self):
        for dt in (1, 2, 3):
            track = next(continuous_tracks(samples(lambda t: 100 + 0.03 * t, dt=dt)))
            profile = ElevationProfile(track, 5)
            whole = profile.totals(300.5, 320.5)
            a, b = profile.totals(300.5, 310.5), profile.totals(310.5, 320.5)
            self.assertAlmostEqual(whole[0], 0.6)
            self.assertAlmostEqual(whole[1], 0)
            self.assertAlmostEqual(whole[0], a[0] + b[0])

    def test_missing_altitude_is_unknown_and_does_not_bridge_gaps(self):
        points = samples(lambda t: None if t == 310 else (100 if t < 310 else 120))
        track = next(continuous_tracks(points))
        profile = ElevationProfile(track, 5)
        self.assertEqual(profile.totals(300, 320), (None, None))
        self.assertEqual(profile.totals(320, 340), (0, 0))
        window = next(extract_windows("s", "d", points))
        self.assertIsNone(window["ascent_ratio"])
        self.assertIsNone(window["descent_ratio"])

    def test_smoothing_does_not_use_future_altitude(self):
        points = samples(lambda t: 100 + t * 0.01)
        before = next(extract_windows("s", "d", points))
        for point in points:
            if point["elapsed_s"] > 320:
                point["altitude_m"] += 100
        after = next(extract_windows("s", "d", points))
        self.assertEqual(before, after)

    def test_limits_are_independent_and_validated(self):
        settings = replace(SETTINGS, max_ascent_ratio=0.03, max_descent_ratio=0.01)
        self.assertTrue(
            list(
                extract_windows(
                    "s", "d", samples(lambda t: t * 0.06), settings=settings
                )
            )
        )
        self.assertFalse(
            list(
                extract_windows(
                    "s", "d", samples(lambda t: -t * 0.06), settings=settings
                )
            )
        )
        for key in ("max_ascent_ratio", "max_descent_ratio", "altitude_smoothing_s"):
            for value in (0, -1, float("nan"), float("inf")):
                with self.assertRaises(ValueError):
                    ProgressSettings(**{key: value})


if __name__ == "__main__":
    unittest.main()
