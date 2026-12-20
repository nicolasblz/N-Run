import unittest
from run.maximum_speed import best_passage


class MaximumSpeedTests(unittest.TestCase):
    def points(self,speed=7):
        return [dict(elapsed_s=t,valid_duration_s=1,timer_active=1,chain_id=1,
                     distance_increment_m=speed,altitude_m=10) for t in range(1,41)]

    def test_known_flat_speed_without_hr_or_warmup(self):
        result=best_passage(self.points())
        self.assertAlmostEqual(result['speed_mps'],7)
        self.assertEqual(result['duration_s'],5)
        self.assertEqual(result['distance_m'],35)

    def test_rejects_uphill_downhill_and_missing_elevation(self):
        for slope in (.15,-.15,None):
            points=self.points()
            for p in points:p['altitude_m']=None if slope is None else 20+slope*p['elapsed_s']
            self.assertIsNone(best_passage(points))

    def test_spike_does_not_become_maximum(self):
        points=self.points(4)
        points[20]['distance_increment_m']=60
        self.assertAlmostEqual(best_passage(points)['speed_mps'],4)

    def test_distance_jump_and_delayed_speed(self):
        points = self.points(8)[:8]
        for p in points:
            p["speed_mps"] = 3
        self.assertIsNone(best_passage(points))
        points[-1]["speed_mps"] = 7
        result = best_passage(points)
        self.assertEqual(result["start_s"], 0)
        self.assertEqual(result["distance_m"], 40)

    def test_does_not_bridge_pause(self):
        points=self.points()[:9]
        points[4]['timer_active']=0
        self.assertIsNone(best_passage(points))

    def test_rejects_unbalanced_two_and_a_half_second_halves(self):
        points = self.points()[:5]
        for p, step in zip(points, (4, 4, 6, 8, 8)):
            p["distance_increment_m"] = step
        self.assertIsNone(best_passage(points))

    def test_multi_second_distance_error_on_flat_terrain(self):
        points = self.points()[:5]
        for p, step, kmh in zip(points, (6.08, 7.71, 10.62, 10.33, 6.87),
                                (8.67, 8.77, 12.16, 12.16, 10.14)):
            p.update(distance_increment_m=step, speed_mps=kmh / 3.6)
        self.assertIsNone(best_passage(points))
