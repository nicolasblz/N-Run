import unittest
from dataclasses import replace

from run.performance_score import (
    PARAMETERS,
    PerformanceParameters,
    performance_value,
)
from run.performance_stability import assess, neighbors


class PerformanceStabilityTests(unittest.TestCase):
    def effort(self, **changes):
        return dict(
            dict(session_id="a", speed=4, seconds=1200, repetition=None, recovery=None),
            **changes,
        )

    def test_behavior_is_coherent_throughout_the_parameter_neighborhood(self):
        for parameters in (PARAMETERS, *neighbors()):
            with self.subTest(parameters=parameters):
                continuous = self.effort()
                repeated = self.effort(repetition=600, recovery=0.1)
                self.assertGreater(
                    performance_value(continuous, parameters),
                    performance_value(repeated, parameters),
                )
                self.assertGreater(
                    performance_value(dict(repeated, seconds=1800), parameters),
                    performance_value(repeated, parameters),
                )
                self.assertLess(
                    performance_value(dict(repeated, recovery=0.5), parameters),
                    performance_value(repeated, parameters),
                )
                self.assertGreater(
                    performance_value(dict(repeated, repetition=900), parameters),
                    performance_value(repeated, parameters),
                )
        five_k = self.effort(speed=5000 / 1200)
        sprint = self.effort(speed=400 / 60, seconds=60)
        self.assertGreater(performance_value(five_k), performance_value(sprint))
        self.assertGreater(
            performance_value(self.effort(speed=400 / 55, seconds=55)),
            performance_value(sprint),
        )

    def test_stability_metrics_are_reproducible_and_invariant_to_speed_units(self):
        rows = [self.effort(session_id=str(i), speed=3 + i * 0.05) for i in range(24)]
        result = assess(rows)
        self.assertEqual(result["perturbations"], 42)
        self.assertEqual(result["mean_rank_correlation"], 1)
        self.assertEqual(result["mean_top_retention"], 1)
        self.assertEqual(result["mean_significant_reversal_rate"], 0)
        self.assertEqual(
            result, assess([dict(row, speed=row["speed"] * 1.3) for row in rows])
        )
        self.assertTrue(all(lo == hi for lo, hi in result["rank_ranges"].values()))

    def test_invalid_parameters_and_inputs_are_rejected(self):
        for changes in (
            dict(recovery_exponent=-1),
            dict(short_effort_seconds=0),
            dict(work_duration_exponent=0.01, repetition_share_exponent=0.02),
            dict(short_effort_exponent=float("nan")),
        ):
            with self.assertRaises(ValueError):
                replace(PARAMETERS, **changes)
        self.assertIsInstance(PARAMETERS, PerformanceParameters)
        with self.assertRaises(ValueError):
            list(neighbors(relative_change=0))
        with self.assertRaises(ValueError):
            assess([self.effort()])
