import unittest

from run.session_detail import sprint_estimates


class SprintEstimatesTests(unittest.TestCase):
    def test_crossing_requires_continuous_samples_within_lap(self):
        lap = dict(start_s=100, end_s=108.4, distance_m=60,
                   intensity="active", recorded_distance=True)
        work = [dict(lap, distance_m=64)]
        points = [dict(elapsed_s=100+i, chain_id=1, valid_duration_s=1,
                       distance_increment_m=7) for i in range(13)]

        def estimate():
            return sprint_estimates(work, [lap], points)[0]["duration_s"]

        self.assertAlmostEqual(estimate(), 8 + 4/7)
        lap["distance_m"] = 56
        self.assertEqual(estimate(), 8)
        lap["distance_m"] = 64
        self.assertIsNone(estimate())
        lap["distance_m"] = 60
        points[4]["chain_id"] = 2
        self.assertIsNone(estimate())
        del points[4]
        self.assertIsNone(estimate())
