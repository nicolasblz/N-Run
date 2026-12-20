import unittest

from run.endurance_score import (
    effort_values,
    score_sessions,
    fit_endurance_scale,
    apply_endurance_scale,
)
from run.score_scale import score_series


class EnduranceScoreTests(unittest.TestCase):
    def run_row(self, sid, km, seconds, ascent=0, **extra):
        return dict(
            session_id=sid,
            status="ok",
            distance_m=km * 1000,
            elapsed_s=seconds,
            ascent_m=ascent,
            **extra,
        )

    def test_whole_history_normalization_and_elevation(self):
        rows = [
            self.run_row("marathon", 42.195, 12600),
            self.run_row("long", 30, 9000),
            self.run_row("trail", 25, 10800, 500),
        ]
        raw = effort_values(rows)
        self.assertAlmostEqual(raw["marathon"], 42.195**2 / 3.5)
        self.assertAlmostEqual(raw["long"], 30**2 / 2.5)
        self.assertAlmostEqual(raw["trail"], 30**2 / 3)
        scores = score_sessions(rows)
        self.assertGreater(scores["marathon"], scores["long"])
        self.assertGreater(scores["long"], scores["trail"])
        self.assertEqual(
            scores,
            score_series(
                raw, {}, fit=fit_endurance_scale, evaluate=apply_endurance_scale
            )[0],
        )
        self.assertEqual(score_sessions([]), {})

    def test_pauses_count_and_all_categories_are_eligible(self):
        rows = [
            self.run_row("easy", 10, 3600, category="easy/easy_run"),
            self.run_row("speed", 10, 7200, category="speed", timer_s=3600),
        ]
        self.assertEqual(effort_values(rows), dict(easy=100, speed=50))
        rows.append(self.run_row("third", 10, 5400))
        self.assertTrue(all(v is not None for v in score_sessions(rows).values()))

    def test_missing_and_invalid_measurements_remain_absent(self):
        row = self.run_row("a", 10, 3600)
        for field, value in (
            ("distance_m", 0),
            ("elapsed_s", None),
            ("ascent_m", None),
            ("ascent_m", -1),
            ("elapsed_s", float("nan")),
            ("status", "error"),
        ):
            self.assertEqual(score_sessions([dict(row, **{field: value})]), {"a": None})

    def test_progress_uses_only_earlier_dates_without_a_cap(self):
        from run.endurance_score import progress_scores

        rows = [
            dict(self.run_row("a", 10, 3600), date="2026-01-01"),
            dict(self.run_row("same_day", 20, 3600), date="2026-01-01"),
            dict(self.run_row("third", 15, 3600), date="2026-01-01"),
            dict(self.run_row("record", 30, 3600), date="2026-01-02"),
            dict(self.run_row("later", 10, 3600), date="2026-01-03"),
        ]
        result = progress_scores(list(reversed(rows)))
        for sid in ("a", "same_day", "third"):
            self.assertIsNone(result[sid])
        self.assertGreater(result["record"], 100)
        self.assertLess(result["later"], result["record"])
        future = dict(self.run_row("future", 100, 3600), date="2026-02-01")
        self.assertEqual(
            {
                k: v
                for k, v in progress_scores(rows + [future]).items()
                if k != "future"
            },
            result,
        )

    def test_exceptional_best_preserves_raw_ratios(self):
        values = [10, 20, 30, 40, 50, 60, 70, 80, 300]
        scale = fit_endurance_scale(values)
        self.assertEqual(scale, 300)
        self.assertEqual(apply_endurance_scale(300, scale), 100)
        self.assertEqual(apply_endurance_scale(180, scale), 60)
        self.assertEqual(apply_endurance_scale(90, scale), 30)
        self.assertEqual(apply_endurance_scale(600, scale), 100)
        self.assertEqual(apply_endurance_scale(600, scale, maximum=None), 200)

    def test_ordinary_best_can_remain_below_100(self):
        values = [10, 20, 30, 40, 50, 60, 70, 80, 90]
        scale = fit_endurance_scale(values)
        self.assertEqual(scale, 130)
        self.assertEqual(apply_endurance_scale(90, scale), 69)
        self.assertIsNone(fit_endurance_scale([10, 20, None, float("inf")]))
        self.assertIsNone(apply_endurance_scale(None, scale))
        self.assertIsNone(apply_endurance_scale(10, None))
