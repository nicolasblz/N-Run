import unittest
from run.performance_score import (
    effort_summary,
    performance_value,
    performance_summary,
    reference_weight,
    score_sessions,
)


class PerformanceScoreTests(unittest.TestCase):
    def test_sprint_uses_recorded_distance_instead_of_sample_overshoot(self):
        session = dict(session_id="s", date="2026-01-01", status="ok",
                       category="sprint", work_distance_m=180, work_s=27)
        work = [dict(role="work", series_index=1, repetition_index=i,
                     distance_m=66, duration_s=9) for i in range(3)]
        result = effort_summary(session, work)
        self.assertAlmostEqual(result["speed"], 180 / 27)

    def summary(self, sid, speed=4, seconds=480, day="2026-01-01"):
        return dict(
            session_id=sid,
            date=day,
            category="speed",
            seconds=seconds,
            speed=speed,
            repetition=30,
            recovery=1,
        )

    def test_work_volume_repetition_length_and_recovery_have_expected_effect(self):
        target = self.summary("base", speed=4, seconds=960)
        target.update(repetition=480, recovery=120 / 960)
        base = performance_value(target)
        self.assertGreater(performance_value(dict(target, seconds=1440)), base)
        self.assertGreater(performance_value(dict(target, repetition=600)), base)
        self.assertGreater(performance_value(dict(target, speed=4.1)), base)
        self.assertLess(performance_value(dict(target, recovery=1)), base)
        stronger = dict(target, seconds=1800, repetition=600, recovery=240 / 1800)
        self.assertGreater(performance_value(stronger), base)
        self.assertAlmostEqual(
            base,
            4
            * (960 / 1200) ** 0.07
            * (960 / 1080) ** 0.30
            * (480 / 960) ** 0.02
            * (1 + 120 / 960) ** -0.06,
        )

    def test_format_weights_penalize_repetitions_and_recovery(self):
        target = self.summary("a")
        self.assertEqual(reference_weight(target, self.summary("b")), 1)
        self.assertLess(
            reference_weight(target, dict(self.summary("b"), repetition=120)), 0.1
        )
        self.assertLess(
            reference_weight(target, dict(self.summary("b"), recovery=3)), 1
        )
        self.assertGreater(
            reference_weight(target, self.summary("b", seconds=600)), 0.1
        )

    def test_duration_cutoff_includes_boundaries_and_is_symmetric(self):
        target = self.summary("a", seconds=600)
        for seconds in (400, 600, 900):
            reference = self.summary("b", seconds=seconds)
            self.assertGreater(reference_weight(target, reference), 0)
            self.assertGreater(reference_weight(reference, target), 0)
        for seconds in (399.9, 900.1):
            reference = self.summary("b", seconds=seconds)
            self.assertEqual(reference_weight(target, reference), 0)
            self.assertEqual(reference_weight(reference, target), 0)

    def test_group_split_laps_and_ignore_hr_and_recovery_speed(self):
        run = dict(session_id="a", date="2026-01-01", category="speed", status="ok")
        rows = [
            dict(
                session_id="a",
                role="work",
                series_index=1,
                repetition_index=1,
                duration_s=10,
                distance_m=40,
            ),
            dict(
                session_id="a",
                role="work",
                series_index=1,
                repetition_index=1,
                duration_s=20,
                distance_m=100,
            ),
            dict(session_id="a", role="recovery", duration_s=30, distance_m=20),
        ]
        summary = effort_summary(run, rows)
        self.assertEqual(summary["repetition"], 30)
        self.assertEqual(summary["speed"], 140 / 30)
        self.assertEqual(summary["recovery"], 1)
        self.assertEqual(
            effort_summary(dict(run, avg_heart_rate_bpm=200), rows), summary
        )
        easy = dict(run, category="easy/easy_run", timer_s=1800, distance_m=5000)
        self.assertEqual(effort_summary(easy, rows)["seconds"], 1800)
        event = dict(duration_s=60, distance_m=400)
        self.assertEqual(
            effort_summary(dict(run, category="performance/test"), rows, event)[
                "speed"
            ],
            400 / 60,
        )

    def test_races_and_tests_share_one_cohort(self):
        sessions = [
            dict(
                session_id=str(i),
                date=f"2026-01-{i + 1:02d}",
                status="ok",
                category="performance/test" if i % 2 else "performance/race",
                timer_s=seconds,
                distance_m=distance,
            )
            for i, (distance, seconds) in enumerate(
                (
                    (10000, 3000),
                    (10000, 2700),
                    (10070, 2472),
                    (9930, 3600),
                    (5000, 1200),
                )
            )
        ]
        events = {
            s["session_id"]: dict(duration_s=s["timer_s"], distance_m=s["distance_m"])
            for s in sessions
        }
        summaries = [effort_summary(s, [], events[s["session_id"]]) for s in sessions]
        self.assertGreater(reference_weight(summaries[0], summaries[1]), 0)
        self.assertLess(reference_weight(summaries[0], summaries[1]), 1)
        same_time = dict(summaries[0], distance_m=5000, speed=5000 / 3000)
        self.assertEqual(reference_weight(summaries[0], same_time), 1)
        self.assertEqual(reference_weight(summaries[0], summaries[4]), 0)
        result = score_sessions(sessions, [], events)
        self.assertIsNotNone(result["performance_scores"]["2"])
        self.assertIsNotNone(result["performance_scores"]["4"])
        self.assertIsNone(result["performance_progress_scores"]["2"])
        self.assertIsNotNone(result["performance_progress_scores"]["3"])

    def test_progress_uses_only_earlier_days(self):
        sessions = [
            dict(
                session_id=str(i),
                date=f"2026-01-{i + 1:02d}",
                status="ok",
                category="long/steady",
                timer_s=1800,
                distance_m=5000 + i * 100,
            )
            for i in range(5)
        ]
        before = score_sessions(sessions, [], {})
        self.assertIsNone(before["performance_progress_scores"]["2"])
        self.assertIsNotNone(before["performance_progress_scores"]["3"])
        sessions.append(
            dict(sessions[-1], session_id="future", date="2026-02-01", distance_m=9000)
        )
        sessions.append(
            dict(sessions[-1], session_id="other", category="easy/easy_run")
        )
        after = score_sessions(sessions, [], {})
        for sid in ("0", "1", "2", "3", "4"):
            self.assertEqual(
                before["performance_progress_scores"][sid],
                after["performance_progress_scores"][sid],
            )
        self.assertIsNone(after["performance_scores"]["other"])
        self.assertEqual(after["performance_scores"]["future"], 100)
        self.assertGreater(after["performance_progress_scores"]["future"], 100)
        self.assertTrue(
            all(
                value is None or 0 <= value <= 100
                for value in after["performance_scores"].values()
            )
        )

    def test_specific_distances_share_a_cohort(self):
        sessions = [
            dict(
                session_id=str(i),
                date=f"2026-01-{i + 1:02d}",
                status="ok",
                category=f"specific/{kind}",
            )
            for i, kind in enumerate(("5k", "10k", "half_marathon", "marathon"))
        ]
        intervals = [
            dict(
                session_id=str(i),
                role="work",
                duration_s=600,
                distance_m=2000 + i * 50,
                series_index=1,
                repetition_index=1,
            )
            for i in range(4)
        ]
        result = score_sessions(sessions, intervals, {})
        self.assertTrue(
            all(v is not None for v in result["performance_scores"].values())
        )
        self.assertIsNotNone(result["performance_progress_scores"]["3"])

    def test_performance_summary_uses_mean_repetition_and_internal_recovery(self):
        session = dict(
            session_id="a", date="2026-01-01", status="ok", category="threshold"
        )

        def work(rep, seconds):
            return dict(
                role="work",
                duration_s=seconds,
                distance_m=seconds * 4,
                series_index=1,
                repetition_index=rep,
            )

        rows = [
            dict(role="recovery", duration_s=300),
            work(1, 60),
            work(1, 120),
            dict(role="recovery", duration_s=60),
            work(2, 300),
            dict(role="recovery", duration_s=600),
        ]
        summary = performance_summary(session, rows)
        self.assertEqual(summary["repetition"], 240)
        self.assertEqual(summary["recovery"], 60 / 480)
        continuous = dict(
            session, category="long/steady", timer_s=1800, distance_m=6000
        )
        self.assertAlmostEqual(
            performance_value(performance_summary(continuous, rows)),
            (6000 / 1800) * (1800 / 1200) ** 0.07 * (1800 / 1920) ** 0.30,
        )

    def test_first_sprint_uses_global_performance_references(self):
        sessions = [
            dict(session_id=str(i), date=f"2026-01-{i+1:02d}", status="ok",
                 category="speed" if i < 5 else "sprint")
            for i in range(6)
        ]
        intervals = [
            dict(session_id=s["session_id"], role="work", series_index=1,
                 repetition_index=j, distance_m=60, duration_s=10 - i / 5)
            for i, s in enumerate(sessions) for j in range(6)
        ]
        result = score_sessions(sessions, intervals, {})
        self.assertIsNotNone(result["performance_scores"]["5"])
        self.assertIsNotNone(result["performance_progress_scores"]["5"])
        sessions[-1]["category"] = "speed"
        self.assertEqual(result, score_sessions(sessions, intervals, {}))

    def test_all_easy_subtypes_have_no_performance_scores(self):
        for category in (
            "easy/easy_run",
            "easy/base",
            "easy/warm_up",
            "easy/activation",
        ):
            with self.subTest(category=category):
                sessions = [
                    dict(
                        session_id=str(i),
                        date=f"2026-01-{i + 1:02d}",
                        status="ok",
                        category=category,
                        timer_s=1800,
                        distance_m=5000 + i * 100,
                    )
                    for i in range(6)
                ]
                intervals = [
                    dict(
                        session_id=s["session_id"],
                        role="work",
                        duration_s=1800,
                        distance_m=s["distance_m"],
                        series_index=1,
                        repetition_index=1,
                    )
                    for s in sessions
                ]
                result = score_sessions(sessions, intervals, {})
                for scores in result.values():
                    self.assertTrue(all(value is None for value in scores.values()))

    def test_different_workout_categories_share_global_references(self):
        sessions = [
            dict(
                session_id=str(i),
                date=f"2026-01-{i + 1:02d}",
                status="ok",
                category=category,
            )
            for i, category in enumerate(
                ("speed", "threshold", "specific/5k", "long/intervals")
            )
        ]
        intervals = [
            dict(
                session_id=str(i),
                role="work",
                duration_s=600,
                distance_m=2000 + i * 50,
                series_index=1,
                repetition_index=1,
            )
            for i in range(4)
        ]
        result = score_sessions(sessions, intervals, {})
        self.assertTrue(
            all(v is not None for v in result["performance_scores"].values())
        )
        self.assertIsNotNone(result["performance_progress_scores"]["3"])

    def test_short_effort_correction_applies_smoothly_to_continuous_and_intervals(self):
        short = dict(self.summary("short", seconds=60), repetition=None, recovery=None)
        long = dict(short, seconds=600)
        ratio = performance_value(short) / performance_value(long)
        self.assertLess(ratio, (60 / 600) ** 0.06)
        repeated = dict(short, seconds=480, repetition=30, recovery=1)
        self.assertGreater(performance_value(repeated), performance_value(short))
