from collections import Counter
from dataclasses import replace
from datetime import date, timedelta
from math import exp
import unittest

from run.hr_windows import extract_windows as _extract_windows
from run.progress_model import (
    nonoverlapping,
    fit_day as _fit_day,
    summarize as _summarize,
    speed_at,
    hr_at,
    pace_at,
    inspect_day,
    fit_pace_relation,
    quantile,
    robust_fit,
)
from run.progress_settings import ProgressSettings

SETTINGS = ProgressSettings(
    window_s=30,
    max_hr_range_bpm=5,
    context_s=60,
    max_speed_cv=0.05,
    minimum_hr_span_bpm=15,
    history_days=30,
    minimum_sessions=0,
    targets_bpm=(150, 160, 170, 180, 190, 195, 200),
)


def extract_windows(*args, settings=SETTINGS, **kwargs):
    return _extract_windows(*args, settings=settings, **kwargs)


def fit_day(windows, day, settings=SETTINGS, **kwargs):
    return _fit_day(windows, day, settings, **kwargs)


def summarize(fit, settings=SETTINGS):
    return _summarize(fit, settings)


def samples(dt=1, end=600):
    return [
        dict(
            session_id="s",
            elapsed_s=t,
            valid_duration_s=dt,
            distance_increment_m=3 * dt,
            distance_m=3 * t,
            speed_mps=3,
            heart_rate_bpm=150,
            altitude_m=None,
            timer_active=1,
            chain_id=0,
        )
        for t in range(dt, end + 1, dt)
    ]


def history():
    result = []
    for day in range(6):
        for i, hr in enumerate(range(140, 201, 5)):
            v = 3 * exp(0.006 * (hr - 160))
            result.append(
                dict(
                    session_id=str(day),
                    chain_id=0,
                    date=(date(2026, 1, 1) + timedelta(days=day)).isoformat(),
                    start_s=300 + i * 30,
                    end_s=330 + i * 30,
                    duration_s=30,
                    avg_heart_rate_bpm=hr,
                    speed_mps=v,
                    pace_s_per_km=1000 / v,
                )
            )
    return result


class ProgressTests(unittest.TestCase):
    def test_zero_context_accepts_short_work_without_including_recovery(self):
        intervals = [
            dict(role="recovery", start_s=300, end_s=330),
            dict(role="work", start_s=330, end_s=360),
        ]
        config = replace(SETTINGS, window_s=20, context_s=0)
        rows = list(
            extract_windows(
                "s", "2026-01-01", samples(), settings=config, intervals=intervals
            )
        )
        self.assertEqual(rows[0]["start_s"], 330)
        self.assertEqual(rows[0]["context_start_s"], 330)
        with_context = list(
            extract_windows(
                "s",
                "2026-01-01",
                samples(),
                settings=replace(config, context_s=30),
                intervals=intervals,
            )
        )
        self.assertFalse(
            any(330 <= w["start_s"] and w["end_s"] <= 360 for w in with_context)
        )

    def test_variant_comparison_scores_identical_held_out_observations(self):
        from run.progress_validation import compare_variants

        points = history()
        sessions = [
            dict(
                session_id=str(i),
                date=(date(2026, 1, 1) + timedelta(days=i)).isoformat(),
                status="ok",
                measured_s=390,
            )
            for i in range(6)
        ]
        result = compare_variants(
            {"a": points, "b": points}, sessions, points, SETTINGS
        )
        self.assertEqual(result["a"], result["b"])
        self.assertGreater(result["a"]["common_test_windows"], 0)
        self.assertLess(result["a"]["mae_pace"], 1e-5)
        self.assertEqual(result["a"]["total_minutes"], 39)
        empty = compare_variants({"a": []}, [], [], SETTINGS)["a"]
        self.assertIsNone(empty["mae_bpm"])

    def test_recovery_and_post_effort_exclusion_exact_boundaries(self):
        from run.hr_windows import recovery_exclusions, exclusion_reason

        intervals = [
            dict(role="work", start_s=300, end_s=330),
            dict(role="recovery", start_s=330, end_s=390),
            dict(role="work", start_s=390, end_s=420),
            dict(role="cool_down", start_s=420, end_s=900),
        ]
        for delay in (60, 90, 120):
            ranges = recovery_exclusions(intervals, delay)
            self.assertIsNone(exclusion_reason(300, 330, ranges))
            self.assertEqual(exclusion_reason(320, 340, ranges), "recovery")
            self.assertEqual(exclusion_reason(390, 440, ranges), "post_effort")
            self.assertEqual(
                exclusion_reason(420 + delay - 1, 450 + delay, ranges), "post_effort"
            )
            self.assertIsNone(exclusion_reason(420 + delay, 450 + delay, ranges))
        self.assertEqual(
            recovery_exclusions([dict(role="steady", start_s=0, end_s=900)], 90), []
        )

    def test_excluded_windows_preserve_context_and_greedy_selection(self):
        intervals = [
            dict(role="work", start_s=300, end_s=330),
            dict(role="recovery", start_s=330, end_s=390),
            dict(role="work", start_s=390, end_s=420),
        ]
        for delay in (60, 90, 120):
            s = replace(SETTINGS, post_effort_delay_s=delay)
            counts = Counter()
            all_windows = list(
                extract_windows(
                    "s",
                    "2026-01-01",
                    samples(end=900),
                    counts,
                    settings=s,
                    intervals=intervals,
                )
            )
            self.assertEqual(
                next(w for w in all_windows if w["start_s"] >= 420)["context_start_s"],
                420 + delay,
            )
            direct = list(
                extract_windows(
                    "s",
                    "2026-01-01",
                    samples(end=900),
                    settings=s,
                    intervals=intervals,
                    overlapping=False,
                )
            )
            self.assertEqual(direct, nonoverlapping(all_windows))
            self.assertEqual(
                counts["candidates"],
                sum(v for k, v in counts.items() if k != "candidates"),
            )
        with self.assertRaises(ValueError):
            ProgressSettings(post_effort_delay_s=-1)

    def test_inspection_uses_one_curve_and_includes_summary_targets(self):
        result = inspect_day(history(), "2026-01-06", SETTINGS)
        for point in result["curve"]:
            self.assertAlmostEqual(
                hr_at(result["model"], point["pace_s_per_km"]),
                point["heart_rate_bpm"],
            )
        for hr, value in result["paces"].items():
            self.assertIn(
                dict(heart_rate_bpm=int(hr), pace_s_per_km=value["seconds_per_km"]),
                result["curve"],
            )
        for pace, hr in result["heart_rates"].items():
            self.assertAlmostEqual(pace_at(result["model"], hr), int(pace))
            self.assertIn(hr, [p["heart_rate_bpm"] for p in result["curve"]])
        self.assertEqual(inspect_day([], "2026-01-06", SETTINGS)["curve"], [])

    def test_inspection_hides_predictions_above_max_heart_rate_in_both_directions(self):
        day = "2026-01-06"
        uncapped = inspect_day(history(), day, SETTINGS)
        cap = uncapped["heart_rates"]["300"]
        capped = inspect_day(history(), day, SETTINGS, maximum_hr=cap)
        self.assertIsNone(capped["heart_rates"]["255"])
        self.assertEqual(capped["heart_rates"]["300"], cap)
        self.assertIsNone(capped["paces"]["190"])
        self.assertEqual(capped["paces"]["170"], uncapped["paces"]["170"])
        self.assertEqual(capped["model"], uncapped["model"])
        self.assertEqual(max(point["heart_rate_bpm"] for point in capped["curve"]), cap)

    def test_seconds_and_boundaries(self):
        for dt in (1, 2, 3):
            rows = list(extract_windows("s", "2026-01-01", samples(dt)))
            self.assertEqual(rows[0]["start_s"], 300)
            self.assertEqual(rows[0]["end_s"], 330)
            self.assertEqual(len(rows), 271)
            self.assertAlmostEqual(rows[0]["pace_s_per_km"], 1000 / 3)
            self.assertEqual(rows[0]["hr_coverage"], 1)

    def test_hr_range_exactly_five_and_missing(self):
        p = samples()
        for i in range(300, 330):
            p[i]["heart_rate_bpm"] = 150 + (i % 2) * 5
        rows = list(extract_windows("s", "d", p))
        self.assertEqual(rows[0]["hr_range_bpm"], 5)
        p[310]["heart_rate_bpm"] = 156
        self.assertNotIn(300, [w["start_s"] for w in extract_windows("s", "d", p)])
        p[310]["heart_rate_bpm"] = None
        self.assertNotIn(300, [w["start_s"] for w in extract_windows("s", "d", p)])

    def test_pause_gap_chain_and_transition(self):
        for field, value in [
            ("timer_active", 0),
            ("valid_duration_s", 0),
            ("chain_id", 1),
            ("valid_duration_s", 4),
        ]:
            p = samples()
            p[310][field] = value
            rows = list(extract_windows("s", "d", p))
            self.assertTrue(
                all(not (w["context_start_s"] < 311 <= w["end_s"]) for w in rows)
            )
        p = samples()
        for r in p[300:330]:
            r["distance_increment_m"] = 5
        self.assertNotIn(300, [w["start_s"] for w in extract_windows("s", "d", p)])

    def test_quantized_distance_and_time_weighting(self):
        p = samples()
        for i, r in enumerate(p):
            r["distance_increment_m"] = 2 if i % 2 else 4
        self.assertEqual(len(list(extract_windows("s", "d", p))), 271)
        p = samples(dt=3)
        p[100]["heart_rate_bpm"] = 153
        w = next(extract_windows("s", "d", p))
        self.assertAlmostEqual(w["avg_heart_rate_bpm"], 150.3)

    def test_late_windows_and_config(self):
        rows = list(extract_windows("s", "d", samples(end=3700)))
        self.assertEqual(rows[-1]["end_s"], 3700)
        s = replace(SETTINGS, window_s=20)
        self.assertNotEqual(s.fingerprint(), SETTINGS.fingerprint())
        self.assertEqual(
            next(extract_windows("s", "d", samples(), settings=s))["duration_s"], 20
        )

    def test_nonoverlap_is_deterministic(self):
        rows = list(extract_windows("s", "d", samples()))
        selected = nonoverlapping(rows[::-1])
        self.assertEqual(len(selected), 10)
        self.assertTrue(
            all(a["end_s"] <= b["start_s"] for a, b in zip(selected, selected[1:]))
        )

    def test_rare_and_extrapolated_targets_are_published(self):
        fit = fit_day(history(), "2026-01-06")
        result = summarize(fit)
        self.assertAlmostEqual(
            result["paces"]["160"]["seconds_per_km"], 1000 / 3, places=5
        )
        self.assertAlmostEqual(
            hr_at(fit["model"], 1000 / speed_at(fit["model"], 170)), 170
        )
        self.assertIsNotNone(result["paces"]["200"])
        narrow = [w for w in history() if w["avg_heart_rate_bpm"] <= 190]
        result = summarize(fit_day(narrow, "2026-01-06"))
        self.assertTrue(result["paces"]["200"]["extrapolated"])
        self.assertTrue(result["heart_rate_extrapolated"]["255"])
        self.assertAlmostEqual(
            hr_at(result["model"], result["paces"]["200"]["seconds_per_km"]), 200
        )

    def test_past_only_inclusive_day_and_expiry(self):
        h = history()
        fit = fit_day(h, "2026-01-03")
        self.assertEqual(fit["support_days"], 3)
        self.assertEqual(fit["model"], fit_day(h[:39], "2026-01-03")["model"])
        self.assertEqual(fit_day(h, "2026-01-31")["support_days"], 5)
        self.assertIsNone(fit_day(h, "2026-02-05")["model"])

    def test_insufficient_days_span_negative_slope(self):
        h = history()
        self.assertIsNone(fit_day(h[:13], "2026-01-06")["model"])
        for w in h:
            w["avg_heart_rate_bpm"] = 150
        self.assertIsNone(fit_day(h, "2026-01-06")["model"])
        h = history()
        for w in h:
            w["speed_mps"] = 10 - w["speed_mps"]
        self.assertIsNone(fit_day(h, "2026-01-06")["model"])

    def test_outlier_and_day_weighting(self):
        h = history()
        normal = fit_day(h, "2026-01-06")
        h[4]["speed_mps"] *= 3
        fitted = fit_day(h, "2026-01-06")
        self.assertAlmostEqual(speed_at(fitted["model"], 160), 3, delta=0.02)
        # Replication within one day does not change that day's total weight.
        h = history()
        duplicated = h + [dict(w) for w in h if w["date"] == "2026-01-01"] * 9
        self.assertAlmostEqual(
            fit_day(duplicated, "2026-01-06")["model"]["slope"],
            normal["model"]["slope"],
        )

    def test_counters_partition_candidates(self):
        c = Counter()
        list(extract_windows("s", "d", samples(), c))
        self.assertEqual(
            c["candidates"], sum(v for k, v in c.items() if k != "candidates")
        )

    def test_direct_nonoverlap_matches_greedy_selection(self):
        p = samples()
        for r in p[400:420]:
            r["heart_rate_bpm"] = 170
        for length in (20, 30, 40):
            s = replace(SETTINGS, window_s=length)
            expected = nonoverlapping(extract_windows("s", "d", p, settings=s))
            actual = list(extract_windows("s", "d", p, settings=s, overlapping=False))
            self.assertEqual(expected, actual)
            self.assertEqual(actual, nonoverlapping(iter(actual), presorted=True))
            with self.assertRaises(ValueError):
                nonoverlapping(reversed(actual), presorted=True)

    def test_flat_positive_slope_rejects_both_families(self):
        h = history()
        for w in h:
            w["speed_mps"] = 3 * exp(0.0001 * (w["avg_heart_rate_bpm"] - 160))
        result = summarize(fit_day(h, "2026-01-06"))
        self.assertEqual(result["reason"], "unstable_inverse_slope")
        self.assertTrue(all(value is None for value in result["paces"].values()))
        self.assertTrue(all(value is None for value in result["heart_rates"].values()))

    def test_hr_variation_at_easy_pace_does_not_dominate_fast_prediction(self):
        points = [
            dict(avg_heart_rate_bpm=hr + drift, speed_mps=3 * exp(0.01 * (hr - 160)))
            for hr, count in [
                (150, 2),
                (155, 5),
                (160, 9),
                (165, 5),
                (170, 2),
                (190, 1),
            ]
            for _ in range(count)
            for drift in (-6, 0, 6)
        ]
        weights = [1] * len(points)
        hrs = [p["avg_heart_rate_bpm"] for p in points]
        span = quantile(hrs, weights, 0.9) - quantile(hrs, weights, 0.1)
        model = fit_pace_relation(points, weights, span, 0.001)
        target = 1000 / (3 * exp(0.3))
        error = abs(hr_at(model, target) - 190)
        self.assertLess(error, abs(hr_at(robust_fit(points, weights), target) - 190))
        self.assertAlmostEqual(pace_at(model, hr_at(model, target)), target)

    def test_distinct_session_threshold_and_inclusive_window(self):
        day = date(2026, 1, 6)
        for minimum, days in ((8, 30), (15, 40)):
            with self.subTest(minimum=minimum, days=days):
                s = replace(SETTINGS, minimum_sessions=minimum, history_days=days)
                sessions = [
                    dict(session_id=str(i), date=day.isoformat(), status="ok")
                    for i in range(minimum)
                ]
                h = history()
                self.assertIsNone(fit_day(h, day, s, sessions=sessions[:-1])["model"])
                valid = fit_day(h, day, s, sessions=sessions)
                self.assertIsNotNone(valid["model"])
                self.assertEqual(valid["support_sessions"], minimum)
                self.assertIsNone(
                    fit_day(h, day, s, sessions=sessions[:-1] + [sessions[0]])["model"]
                )
                sessions[-1]["date"] = (day - timedelta(days=days - 1)).isoformat()
                self.assertIsNotNone(fit_day(h, day, s, sessions=sessions)["model"])
                sessions[-1]["date"] = (day - timedelta(days=days)).isoformat()
                self.assertIsNone(fit_day(h, day, s, sessions=sessions)["model"])
                sessions[-1]["date"] = (day + timedelta(days=1)).isoformat()
                self.assertIsNone(fit_day(h, day, s, sessions=sessions)["model"])
