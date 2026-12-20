import unittest
import tempfile
from pathlib import Path
from datetime import date
from run.running_dynamics import extract, estimate, TARGET_PACE_S


class CadenceTests(unittest.TestCase):
    def rows(self):
        target = 1000 / TARGET_PACE_S
        return [
            dict(
                session_id=str(i),
                date=f"2026-12-0{i + 1}",
                duration_s=120,
                speed_mps=target + offset,
                cadence_spm=175 + 10 * offset,
            )
            for i in range(5)
            for offset in (-0.05, 0.05)
        ]

    def test_known_relationship_and_future_exclusion(self):
        rows = self.rows()
        self.assertAlmostEqual(estimate(rows, date(2026, 12, 5)), 175)
        self.assertIsNone(estimate(rows, date(2026, 12, 2)))
        self.assertIsNone(estimate(rows, date(2027, 1, 3)))
        future = dict(rows[0], date="2026-12-06", cadence_spm=999)
        self.assertEqual(
            estimate(rows + [future], date(2026, 12, 5)),
            estimate(rows, date(2026, 12, 5)),
        )

    def test_each_session_weight_is_independent_of_duration(self):
        rows = self.rows()
        rows = [
            dict(r, cadence_spm=r["cadence_spm"] + int(r["session_id"]) * 2)
            for r in rows
        ]
        expected = estimate(rows, date(2026, 12, 5))
        repeated = rows + [r for r in rows if r["session_id"] == "0"] * 10
        self.assertAlmostEqual(estimate(repeated, date(2026, 12, 5)), expected)

    def test_support_duration_and_no_extrapolation(self):
        rows = self.rows()
        self.assertIsNone(
            estimate([dict(r, duration_s=20) for r in rows], date(2026, 12, 5))
        )
        self.assertIsNone(
            estimate(
                [r for r in rows if r["speed_mps"] > 1000 / TARGET_PACE_S],
                date(2026, 12, 5),
            )
        )

    def test_windows_do_not_require_hr_and_exclude_missing_or_hilly_altitude(self):
        speed = 1000 / TARGET_PACE_S
        points = [
            dict(
                elapsed_s=t,
                valid_duration_s=1,
                timer_active=1,
                chain_id=1,
                distance_increment_m=speed,
                heart_rate_bpm=None,
                cadence_spm=175,
                altitude_m=10,
            )
            for t in range(1, 401)
        ]
        rows = list(extract(points))
        self.assertEqual(len(rows), 5)
        self.assertAlmostEqual(rows[0]["cadence_spm"], 175)
        for p in points:
            p["altitude_m"] = p["elapsed_s"] * 0.1
        self.assertEqual(list(extract(points)), [])
        for p in points:
            p["altitude_m"] = None
        self.assertEqual(list(extract(points)), [])

    def test_independent_metrics_known_regressions_and_missing_values(self):
        from run.running_dynamics import METRICS

        for metric, baseline in zip(METRICS, (175, 0.9, 80, 9, 260)):
            with self.subTest(metric=metric):
                rows = [
                    dict(
                        r,
                        **{
                            metric: baseline
                            + 2 * (r["speed_mps"] - 1000 / TARGET_PACE_S)
                        },
                    )
                    for r in self.rows()
                ]
                self.assertAlmostEqual(
                    estimate(rows, date(2026, 12, 5), metric), baseline
                )
                missing = [
                    dict(r, **{metric: None}) if r["session_id"] == "0" else r
                    for r in rows
                ]
                self.assertIsNone(estimate(missing, date(2026, 12, 5), metric))

    def test_stride_available_without_cadence(self):
        speed = 1000 / TARGET_PACE_S
        points = [
            dict(
                elapsed_s=t,
                valid_duration_s=1,
                timer_active=1,
                chain_id=1,
                distance_increment_m=speed,
                heart_rate_bpm=None,
                cadence_spm=None,
                step_length_m=0.9,
                altitude_m=10,
            )
            for t in range(1, 401)
        ]
        rows = list(extract(points))
        self.assertEqual(len(rows), 5)
        self.assertIsNone(rows[0]["cadence_spm"])
        self.assertAlmostEqual(rows[0]["step_length_m"], 0.9)

    def test_targets_use_independent_support_and_regressions(self):
        rows = []
        for target, baseline in ((240, 190), (300, 180), (390, 175)):
            for i in range(5):
                for offset in (-0.05, 0.05):
                    rows.append(dict(session_id=str(i), date=f"2026-12-0{i + 1}",
                                     duration_s=120, target_pace_s=target,
                                     speed_mps=1000 / target + offset,
                                     cadence_spm=baseline + 10 * offset))
        for target, baseline in ((240, 190), (300, 180), (390, 175)):
            self.assertAlmostEqual(estimate(rows, date(2026, 12, 5), target_pace_s=target), baseline)
        sparse = [r for r in rows if r["target_pace_s"] != 240 or r["session_id"] != "0"]
        self.assertIsNone(estimate(sparse, date(2026, 12, 5), target_pace_s=240))
        self.assertAlmostEqual(estimate(sparse, date(2026, 12, 5)), 175)

    def test_extraction_accepts_each_target_with_same_rules(self):
        for target in (240, 300, 390):
            points = [dict(elapsed_s=t, valid_duration_s=1, timer_active=1,
                           chain_id=1, distance_increment_m=1000 / target,
                           cadence_spm=180, altitude_m=10) for t in range(1, 401)]
            self.assertEqual(len(list(extract(points, target))), 5)
            if target != TARGET_PACE_S:
                self.assertEqual(list(extract(points)), [])

    def test_daily_output_and_cache(self):
        from unittest.mock import patch
        from run.running_dynamics import progress, _daily_progress
        sessions = [dict(session_id=str(i), date=f"2026-12-0{i + 1}", status="ok") for i in range(5)]
        rows = [dict(r, target_pace_s=TARGET_PACE_S) for r in self.rows()]
        _daily_progress.cache_clear()
        try:
            with tempfile.TemporaryDirectory() as tmp, patch("run.running_dynamics.observations", return_value=rows) as source:
                directory = Path(tmp) / "data"
                result = progress(directory, sessions, "hash", date(2026, 12, 5))
                self.assertAlmostEqual(result[-1]["paces"]["390"]["cadence_spm"], 175)
                self.assertIsNone(result[-1]["paces"]["240"]["cadence_spm"])
                _daily_progress.cache_clear()  # Simulate a fresh server process.
                self.assertEqual(progress(directory, sessions, "hash", date(2026, 12, 5)), result)
                self.assertEqual(source.call_count, 1)
                with patch("run.running_dynamics.estimate", wraps=estimate) as fit:
                    extended = progress(directory, sessions, "hash", date(2026, 12, 6))
                self.assertEqual({call.args[1] for call in fit.call_args_list}, {date(2026, 12, 6)})
                self.assertEqual(source.call_count, 2)
                self.assertEqual(extended[:-1], result)
                self.assertEqual(progress(directory, sessions, "hash", date(2026, 12, 5)), result)
        finally:
            _daily_progress.cache_clear()

    def test_local_support_and_recency(self):
        rows = self.rows()
        day = date(2026, 12, 5)
        remote = [dict(r, speed_mps=1000 / (TARGET_PACE_S + (25 if i % 2 else -25))) for i, r in enumerate(rows)]
        self.assertIsNone(estimate(remote, day))
        concentrated = [dict(r, date="2026-12-01" if int(r["session_id"]) < 4 else "2026-12-02") for r in rows]
        self.assertIsNone(estimate(concentrated, day))
        self.assertIsNone(estimate(rows, date(2026, 12, 20)))
        self.assertIsNone(estimate([dict(r, duration_s=60) for r in rows], day))
