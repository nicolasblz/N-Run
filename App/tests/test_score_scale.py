import unittest
from math import exp, log

from run.score_scale import (
    apply_scale,
    fit_scale,
    score_series,
)


class ScoreScaleTests(unittest.TestCase):
    def test_median_and_upper_decile_anchors_and_caps(self):
        values = [exp(i / 10) for i in range(11)]
        scale = fit_scale(values)
        self.assertEqual(apply_scale(exp(0.5), scale), 40)
        self.assertEqual(apply_scale(exp(0.9), scale), 80)
        self.assertEqual(apply_scale(exp(2), scale), 100)
        self.assertGreater(apply_scale(exp(2), scale, maximum=None), 100)
        self.assertEqual(apply_scale(exp(-1), scale), 0)

    def test_best_does_not_automatically_get_100_and_ties_are_neutral(self):
        values = {str(i): exp(i / 1000) for i in range(6)}
        scores, _ = score_series(values, {})
        self.assertLess(max(scores.values()), 100)
        self.assertEqual(
            score_series(dict(a=1, b=1, c=1), {})[0], dict(a=40, b=40, c=40)
        )
        self.assertAlmostEqual(fit_scale(values.values())[1], log(1.03))

    def test_invalid_values_small_cohorts_and_temporal_isolation(self):
        values = dict(a=1, b=2, c=3, d=10, e=20, missing=None, invalid=float("inf"))
        dates = dict(
            a="2026-01-01",
            b="2026-01-01",
            c="2026-01-01",
            d="2026-01-02",
            e="2026-01-02",
        )
        scores, progress = score_series(values, dates)
        for sid in ("a", "b", "c", "missing", "invalid"):
            self.assertIsNone(progress[sid])
        self.assertIsNone(scores["missing"])
        self.assertIsNone(scores["invalid"])
        before = score_series({k: v for k, v in values.items() if k != "e"}, dates)[1]
        self.assertEqual(progress["d"], before["d"])
        cohorts = dict(a="one", b="one", c="two", d="two", e="two")
        self.assertIsNone(score_series(values, dates, cohorts)[0]["a"])
        self.assertIsNone(fit_scale([1, 2]))

    def test_continuous_scale_depends_on_effort_gaps_not_ordinal_rank(self):
        values = [exp(i / 10) for i in range(11)]
        scale = fit_scale(values)
        changed = list(values)
        changed[7] = exp(0.85)
        self.assertEqual(scale, fit_scale(changed))
        self.assertEqual(
            apply_scale(exp(0.75), scale), apply_scale(exp(0.75), fit_scale(changed))
        )
        self.assertEqual(apply_scale(exp(0.801), scale), apply_scale(exp(0.802), scale))
        self.assertGreater(
            apply_scale(exp(1), scale) - apply_scale(exp(0.8), scale),
            apply_scale(exp(0.81), scale) - apply_scale(exp(0.8), scale),
        )
        self.assertIsNone(apply_scale(None, scale))
        self.assertIsNone(apply_scale(1, None))

    def test_continuous_progress_is_chronological_and_allows_exceptional_records(self):
        values = dict(a=1, b=1.1, c=1.2, d=2, e=3)
        dates = dict(
            a="2026-01-01",
            b="2026-01-01",
            c="2026-01-01",
            d="2026-01-02",
            e="2026-01-02",
        )
        _, progress = score_series(values, dates)
        for sid in ("a", "b", "c"):
            self.assertIsNone(progress[sid])
        self.assertGreater(progress["d"], 100)
        _, before = score_series({k: v for k, v in values.items() if k != "e"}, dates)
        self.assertEqual(progress["d"], before["d"])
