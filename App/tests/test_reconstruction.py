import copy
from datetime import datetime, timedelta, timezone
import random
import unittest

from run.models import Sample, Settings, Block
from run.labels import dimension
from run.pipeline import describe
from run.fitio import measurements
from run.segmentation import bins


def signal(parts, noise=0.0, seed=7):
    rng, result, time = random.Random(seed), [], 0
    for seconds, speed in parts:
        for _ in range(seconds):
            value = max(0, speed + rng.uniform(-noise, noise))
            result.append(Sample(time, time + 1, value, value))
            time += 1
    return result


class ReconstructionTests(unittest.TestCase):
    def test_pauses_in_easy_run_do_not_create_repetitions(self):
        samples = []
        for chain in range(3):
            for sample in signal([(300, 2.8), (40, 1.8)]):
                offset = chain * 400
                samples.append(
                    Sample(
                        sample.start + offset,
                        sample.end + offset,
                        sample.distance,
                        sample.speed,
                        chain,
                    )
                )
        self.assertEqual(describe(samples)["shape"], "continuous")

    def test_distance_unit_with_boundary_uncertainty(self):
        work = [
            Block(0, t, d, t, d / t, 0)
            for d, t in [
                (443, 105),
                (417, 95),
                (391, 90),
                (413, 95),
                (408, 95),
                (404, 95),
                (411, 95),
                (405, 95),
                (411, 95),
                (399, 90),
            ]
        ]
        self.assertEqual(dimension(work, Settings()), ("distance", 400))

    def test_time_unit_when_speed_varies(self):
        work = [Block(0, 60, d, 60, d / 60, 0) for d in (220, 250, 300, 330)]
        self.assertEqual(dimension(work, Settings()), ("time", 60))

    def test_distance_fallback_is_not_forced_to_time(self):
        work = [Block(0, t, 730, t, 730 / t, 0) for t in (150, 170, 190)]
        self.assertEqual(dimension(work, Settings()), ("distance", 730))

    def test_single_strong_effort(self):
        result = describe(signal([(600, 2.5), (80, 5.0), (600, 2.5)]))
        self.assertEqual(len(result["pattern"]["efforts"]), 1)

    def test_weak_short_fluctuations_are_not_intervals(self):
        result = describe(signal([(90, 2.7), (80, 3.1)] * 10))
        self.assertEqual(result["pattern"]["efforts"], [])

    def test_easy_with_noise(self):
        result = describe(signal([(1800, 2.7)], 0.15))
        self.assertEqual(result["shape"], "continuous")
        self.assertEqual(result["pattern"]["efforts"], [])

    def test_ten_repetitions(self):
        result = describe(
            signal([(300, 2.5)] + [(84, 400 / 84), (60, 2.3)] * 10 + [(300, 2.5)], 0.1)
        )
        self.assertEqual(len(result["pattern"]["efforts"]), 10)
        self.assertTrue(result["structure_label"].startswith("10 x 400 m"))

    def test_edge_repetitions(self):
        result = describe(signal([(84, 400 / 84), (60, 2.3)] * 9 + [(84, 400 / 84)]))
        self.assertEqual(len(result["pattern"]["efforts"]), 10)

    def test_multilevel_effort_not_two_repetitions(self):
        parts = [(300, 2.5)] + [(30, 4.0), (55, 4.8), (60, 2.3)] * 6 + [(300, 2.5)]
        self.assertEqual(len(describe(signal(parts))["pattern"]["efforts"]), 6)

    def test_series(self):
        parts = [(300, 2.5)]
        for series in range(2):
            for rep in range(6):
                parts.append((60, 5.0))
                if rep < 5:
                    parts.append((45, 2.5))
            parts.append((180 if series == 0 else 300, 2.5))
        result = describe(signal(parts))
        self.assertTrue(result["structure_label"].startswith("2 x 6 x 300 m"))
        self.assertIn("R = 3 min", result["recovery_label"])

    def test_pyramid(self):
        parts = [(300, 2.5)]
        for seconds in (30, 60, 90, 120, 90, 60, 30):
            parts += [(seconds, 5.0), (60, 2.5)]
        self.assertEqual(len(describe(signal(parts))["pattern"]["efforts"]), 7)

    def test_short_spike_does_not_hide_sustained_intervals(self):
        parts = [(200, 3.1), (25, 4.2), (400, 3.1)] + [(1000, 3.55), (300, 3.1)] * 3
        result = describe(signal(parts))
        self.assertEqual(len(result["pattern"]["efforts"]), 3)

    def test_progressive_is_not_intervals(self):
        samples = [
            Sample(t, t + 1, 2.5 + t / 3600, 2.5 + t / 3600) for t in range(3600)
        ]
        self.assertEqual(describe(samples)["shape"], "continuous")

    def test_conservation_irregular_sampling(self):
        samples = [Sample(i * 7, (i + 1) * 7, 21, 3) for i in range(50)]
        result = describe(samples)
        self.assertAlmostEqual(result["measured_seconds"], 350)
        self.assertAlmostEqual(sum(b["distance"] for b in result["blocks"]), 1050)

    def test_bins_do_not_bridge_pause(self):
        result = bins([Sample(0, 3, 9, 3, 0), Sample(20, 23, 9, 3, 1)], 5)
        self.assertEqual(len(result), 2)
        self.assertEqual([b.seconds for b in result], [3, 3])

    def test_unknown_recovery_across_pause(self):
        samples = signal([(300, 2.5)] + [(60, 5), (45, 2.5)] * 3)
        later = signal([(60, 5), (45, 2.5)] * 3 + [(300, 2.5)])
        offset = samples[-1].end + 100
        samples += [
            Sample(s.start + offset, s.end + offset, s.distance, s.speed, 1)
            for s in later
        ]
        result = describe(samples)
        self.assertIn(None, result["pattern"]["gaps"])
        self.assertNotIn("R =", result["recovery_label"] or "")

    def test_measurement_input_independent_of_semantics(self):
        origin = datetime(2026, 1, 1, tzinfo=timezone.utc)
        messages = {
            "session_mesgs": [
                {
                    "sport": "running",
                    "start_time": origin,
                    "total_timer_time": 120,
                    "total_distance": 360,
                }
            ],
            "record_mesgs": [
                {
                    "timestamp": origin + timedelta(seconds=i),
                    "distance": i * 3,
                    "speed": 3,
                }
                for i in range(121)
            ],
        }
        mutated = copy.deepcopy(messages)
        mutated["workout_mesgs"] = [{"wkt_name": "10 x 400m"}]
        mutated["workout_step_mesgs"] = [{"duration_distance": 400}]
        mutated["lap_mesgs"] = [{"intensity": "active", "total_distance": 400}]
        self.assertEqual(measurements(messages), measurements(mutated))

    def test_deterministic(self):
        samples = signal([(600, 3)], 0.05)
        self.assertEqual(describe(samples), describe(samples))

    def test_pause_inside_record_is_not_interpolated(self):
        origin = datetime(2026, 1, 1, tzinfo=timezone.utc)
        messages = {
            "session_mesgs": [{"sport": "running", "start_time": origin}],
            "record_mesgs": [
                {"timestamp": origin + timedelta(seconds=i), "distance": i * 3}
                for i in (0, 5, 10)
            ],
            "event_mesgs": [
                {
                    "event": "timer",
                    "event_type": "stop",
                    "timestamp": origin + timedelta(seconds=7),
                }
            ],
        }
        samples, meta = measurements(messages)
        self.assertEqual(sum(s.seconds for s in samples), 5)
        self.assertEqual(len(meta["interruptions"]), 1)

    def test_out_of_order_records_do_not_count_time_or_distance_twice(self):
        origin = datetime(2026, 1, 1, tzinfo=timezone.utc)
        messages = {
            "session_mesgs": [{"sport": "running", "start_time": origin}],
            "record_mesgs": [
                {"timestamp": origin + timedelta(seconds=t), "distance": 3 * t}
                for t in (0, 10, 5, 10, 15)
            ],
        }
        samples, _ = measurements(messages)
        self.assertEqual([(s.start, s.end) for s in samples], [(0, 10), (10, 15)])
        self.assertEqual(sum(s.distance for s in samples), 45)

    def test_timer_events_in_the_same_second_follow_recorded_order(self):
        origin = datetime(2026, 1, 1, tzinfo=timezone.utc)
        messages = {
            "session_mesgs": [{"sport": "running", "start_time": origin}],
            "record_mesgs": [
                {"timestamp": origin + timedelta(seconds=t), "distance": 3 * t}
                for t in (0, 5, 10)
            ],
            "event_mesgs": [
                {
                    "event": "timer",
                    "event_type": kind,
                    "timestamp": origin + timedelta(seconds=5),
                }
                for kind in ("stop", "start")
            ],
        }
        samples, _ = measurements(messages)
        self.assertEqual(sum(s.seconds for s in samples), 10)

    def test_stationary_trace_has_no_running_description(self):
        with self.assertRaisesRegex(ValueError, "No usable running distance"):
            describe(signal([(60, 0)]))


if __name__ == "__main__":
    unittest.main()
