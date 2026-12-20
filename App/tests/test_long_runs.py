import unittest

from run.models import Block, Settings
from run.patterns import detect
from run.recorded import recorded_workout
from run.labels import render
from run.session_labels import canonical_label


class LongRunTests(unittest.TestCase):
    def test_sustained_work_survives_short_pause_without_counting_pause(self):
        blocks = [
            Block(0, 1800, 5000, 1800, 5000 / 1800, 0),
            Block(1800, 2100, 1000, 300, 1000 / 300, 0),
            Block(2117, 4817, 9000, 2700, 9000 / 2700, 1),
            Block(4817, 6617, 5000, 1800, 5000 / 1800, 1),
        ]
        pattern = detect(blocks)
        self.assertEqual(pattern["shape"], "sustained_block")
        self.assertEqual(pattern["efforts"][0].seconds, 3000)
        self.assertEqual(render(blocks, pattern)["structure_label"], "10 km @ 5:00/km")
        interrupted = [
            blocks[0],
            blocks[1],
            Block(2400, 5100, 9000, 2700, 9000 / 2700, 1),
            Block(5100, 6900, 5000, 1800, 5000 / 1800, 1),
        ]
        self.assertFalse(detect(interrupted)["efforts"])

    def test_measured_extension_overrides_single_planned_work_block(self):
        original = [
            Block(0, 1800, 5000, 1800, 5000 / 1800, 0),
            Block(1800, 3300, 5000, 1500, 5000 / 1500, 0),
            Block(3300, 5400, 6000, 2100, 6000 / 2100, 0),
        ]
        laps = [dict(index=i, role="active", block=b) for i, b in enumerate(original)]
        program = dict(
            steps=[
                dict(
                    message_index=i,
                    intensity="active",
                    duration_type="distance",
                    duration_distance=b.distance,
                )
                for i, b in enumerate(original)
            ]
        )
        observed = Block(1800, 3600, 6000, 1800, 6000 / 1800, 0)
        pattern = recorded_workout(laps, program, dict(efforts=[observed]), Settings())
        self.assertEqual(pattern["dimensions"], [("distance", 6000)])
        self.assertEqual(pattern["efforts"], [observed])
        # A large unrelated effort must not replace the executed program.
        unrelated = Block(1800, 4800, 10000, 3000, 10000 / 3000, 0)
        pattern = recorded_workout(laps, program, dict(efforts=[unrelated]), Settings())
        self.assertEqual(pattern["dimensions"], [("distance", 5000)])

    def workout(self, parts):
        blocks, laps, steps = [], [], []
        start = 0
        for i, (distance, pace) in enumerate(parts):
            seconds = distance * pace / 1000
            block = Block(start, start + seconds, distance, seconds, 1000 / pace, 0)
            blocks.append(block)
            laps.append(dict(index=i, role="active", block=block))
            steps.append(
                dict(
                    message_index=i,
                    intensity="active",
                    duration_type="distance",
                    duration_distance=distance,
                )
            )
            start += seconds
        pattern = recorded_workout(laps, dict(steps=steps), detect(blocks), Settings())
        return pattern, render(
            blocks, pattern, program_dimensions=pattern["dimensions"]
        )

    def test_floating_marathon_recoveries_marked_active(self):
        pattern, labels = self.workout(
            [
                (10000, 354),
                (5000, 295),
                (2000, 358),
                (5000, 295),
                (2000, 346),
                (5000, 293),
                (3000, 355),
            ]
        )
        self.assertEqual(len(pattern["efforts"]), 3)
        self.assertEqual(labels["structure_label"], "3 x 5 km @ 4:54/km")
        self.assertEqual(labels["recovery_label"], "r = 2 km")
        self.assertEqual([b.distance for b in pattern["gaps"]], [2000, 2000])

    def test_single_specific_block_excludes_approach_and_return(self):
        pattern, labels = self.workout([(12000, 360), (4000, 300), (2000, 357)])
        self.assertEqual(labels["structure_label"], "4 km @ 5:00/km")
        self.assertIsNone(labels["recovery_label"])

    def test_long_continuous_run_split_by_pause_and_brief_slowdown(self):
        blocks = [
            Block(0, 1606, 4325, 1606, 4325 / 1606, 0),
            Block(1610, 2810, 3354, 1200, 3354 / 1200, 1),
            Block(2810, 2960, 362, 150, 362 / 150, 1),
            Block(2960, 4893, 5302, 1933, 5302 / 1933, 1),
        ]
        pattern = detect(blocks)
        self.assertEqual(pattern["shape"], "continuous")
        self.assertFalse(pattern["efforts"])
        self.assertIsNone(render(blocks, pattern)["recovery_label"])

    def test_steady_published_label_uses_totals_without_seconds(self):
        self.assertEqual(
            canonical_label(
                dict(structure_label="false repetitions"),
                "long/steady",
                13346.57,
                4889.568,
            ),
            "1 h 21 min @ 6:06/km",
        )
