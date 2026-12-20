import unittest

from run.models import Block
from run.program import expand, match_program
from run.pipeline import describe
from test_reconstruction import signal


def step(index, unit, value, role="active"):
    return {
        "message_index": index,
        "duration_type": unit,
        "duration_" + unit: value,
        "intensity": role,
    }


def repeated(unit="distance", value=400, count=10, rest=60):
    return {
        "steps": [
            step(0, unit, value),
            step(1, "time", rest, "recovery"),
            {
                "message_index": 2,
                "duration_type": "repeat_until_steps_cmplt",
                "duration_step": 0,
                "repeat_steps": count,
            },
        ]
    }


def pattern(distances, seconds=80, rest=60):
    work = [Block(0, seconds, d, seconds, d / seconds, 0) for d in distances]
    gaps = [Block(0, rest, rest * 2, rest, 2, 0) for _ in work[1:]]
    return {"efforts": work, "gaps": gaps}


class ProgramTests(unittest.TestCase):
    def test_repeat_count_includes_first_execution(self):
        expanded = expand(repeated())
        self.assertEqual(len(expanded), 20)
        self.assertEqual(sum(s["role"] == "active" for s in expanded), 10)

    def test_nested_repeats(self):
        p = repeated(count=3)
        p["steps"] += [
            step(3, "time", 180, "recovery"),
            {
                "message_index": 4,
                "duration_type": "repeat_until_steps_cmplt",
                "duration_step": 0,
                "repeat_steps": 2,
            },
        ]
        self.assertEqual(sum(s["role"] == "active" for s in expand(p)), 6)

    def test_incomplete_workout_keeps_observed_count(self):
        r = match_program(pattern([400] * 8), repeated(count=10))
        self.assertEqual(r["status"], "matched")
        self.assertEqual(len(r["dimensions"]), 8)
        self.assertEqual(r["planned_efforts"], 10)

    def test_loaded_program_without_work_is_ignored(self):
        self.assertEqual(
            match_program({"efforts": [], "gaps": []}, repeated())["status"],
            "no_observed_efforts",
        )

    def test_conflicting_distances(self):
        self.assertEqual(
            match_program(pattern([800] * 10), repeated())["status"], "mismatch"
        )

    def test_conflicting_recoveries(self):
        self.assertEqual(
            match_program(pattern([400] * 10, rest=180), repeated())["status"],
            "mismatch",
        )

    def test_unknown_recovery_is_not_confirmation(self):
        p = pattern([400] * 3)
        p["gaps"] = [None, None]
        self.assertEqual(match_program(p, repeated())["status"], "mismatch")

    def test_known_recoveries_allow_one_unknown_gap(self):
        p = pattern([400] * 4)
        p["gaps"][1] = None
        self.assertEqual(match_program(p, repeated())["status"], "matched")

    def test_excess_observed_efforts_are_not_deleted(self):
        self.assertEqual(
            match_program(pattern([400] * 11), repeated())["status"], "mismatch"
        )

    def test_ambiguous_units_are_not_forced(self):
        p = {
            "steps": [
                step(0, "distance", 400),
                step(1, "time", 60, "recovery"),
                step(2, "time", 80),
            ]
        }
        self.assertEqual(match_program(pattern([400]), p)["status"], "ambiguous")

    def test_order_is_required(self):
        p = {
            "steps": [
                step(0, "distance", 400),
                step(1, "time", 60, "recovery"),
                step(2, "distance", 800),
            ]
        }
        self.assertEqual(match_program(pattern([800, 400]), p)["status"], "mismatch")

    def test_unsupported_conditional_repeat(self):
        p = {"steps": [{"message_index": 0, "duration_type": "repeat_until_distance"}]}
        self.assertEqual(match_program(pattern([400]), p)["status"], "unsupported")

    def test_expansion_is_bounded(self):
        with self.assertRaises(ValueError):
            expand(repeated(count=2000), limit=100)

    def test_series_recovery_can_replace_last_short_recovery(self):
        p = {
            "steps": [
                step(0, "distance", 400),
                step(1, "time", 30, "recovery"),
                step(2, "time", 180, "recovery"),
                step(3, "distance", 400),
            ]
        }
        r = match_program(pattern([400, 400], rest=180), p)
        self.assertEqual(r["status"], "matched")
        self.assertEqual(r["shortened_recoveries"], 1)

    def test_program_cannot_change_reconstruction_or_pace(self):
        samples = signal([(300, 2.5)] + [(80, 5), (60, 2.5)] * 8 + [(300, 2.5)])
        raw = describe(samples)
        distance = describe(samples, program=repeated())
        timed = describe(samples, program=repeated("time", 80))
        unused = describe(samples, program=repeated("distance", 800))
        for other in (distance, timed, unused):
            for key in (
                "blocks",
                "pattern",
                "shape",
                "measured_seconds",
                "measured_distance_m",
                "session_label",
                "recovery_label",
            ):
                self.assertEqual(raw[key], other[key])
        self.assertTrue(distance["structure_label"].startswith("8 x 400 m @ 3:20/km"))
        self.assertTrue(timed["structure_label"].startswith("8 x 1 min 20 s @ 3:20/km"))
        self.assertEqual(unused["structure_label"], raw["structure_label"])
