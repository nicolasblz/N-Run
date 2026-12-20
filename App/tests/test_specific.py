from dataclasses import replace
from datetime import date, timedelta
import unittest

from run.classification import Category, Session, Work, classify
from run.labels import describe_dimension
from run.specific import Performance, infer_specific, performance_history


class SpecificTests(unittest.TestCase):
    def setUp(self):
        self.day = date(2025, 10, 15)
        self.performance = Performance(
            "test", self.day - timedelta(days=15), 5000, 1330
        )
        self.session = Session(
            "run",
            self.day,
            "",
            "",
            55,
            10,
            (Work(1200 * 264 / 1000, 1200),) * 4,
            True,
            (180,) * 3,
        )

    def test_distance_rounding_preserves_short_and_nominal_distances(self):
        for value, expected in (
            (3191, "3.19 km"),
            (1000, "1 km"),
            (1200, "1.2 km"),
            (400, "400 m"),
            (8123.456, "8.12 km"),
        ):
            self.assertEqual(describe_dimension(("distance", value)), expected)
        self.assertEqual(describe_dimension(("time", 30)), "30 s")

    def test_infers_five_k_without_title_program_or_goal(self):
        match = infer_specific(self.session, [self.performance])
        self.assertEqual(match.category, "specific/5k")
        self.assertEqual(
            classify(self.session, 390, specific_match=match).category,
            Category.SPECIFIC_5K,
        )

    def test_ten_k_and_tempo_are_separated(self):
        reference = replace(self.performance, seconds=1260)
        ten_k = replace(
            self.session, work=(Work(520, 2000),) * 3, recoveries=(150, 150)
        )
        self.assertEqual(infer_specific(ten_k, [reference]).category, "specific/10k")
        timed = replace(ten_k, work_unit="time")
        self.assertIsNone(infer_specific(timed, [reference]))
        self.assertEqual(classify(timed, 390).category, Category.THRESHOLD)
        tempo = replace(
            self.session, work=(Work(480, 480 / 268 * 1000),) * 4, recoveries=(120,) * 3
        )
        self.assertIsNone(infer_specific(tempo, [reference]))

    def test_no_future_same_day_stale_or_self_reference(self):
        for p in (
            replace(self.performance, day=self.day + timedelta(days=1)),
            replace(self.performance, day=self.day),
            replace(self.performance, day=self.day - timedelta(days=91)),
            replace(self.performance, identity=self.session.identity),
        ):
            self.assertIsNone(infer_specific(self.session, [p]))
        current = infer_specific(self.session, [self.performance])
        future = replace(
            self.performance, day=self.day + timedelta(days=1), seconds=1100
        )
        self.assertEqual(
            infer_specific(self.session, [self.performance, future]), current
        )

    def test_short_repetitions_excessive_rest_and_irregular_work_rejected(self):
        for work, rests in (
            ((Work(106, 400),) * 10, (60,) * 9),
            (self.session.work, (500,) * 3),
            ((Work(200, 1200), Work(500, 1200)) * 2, (120,) * 3),
            (self.session.work, ()),
        ):
            self.assertIsNone(
                infer_specific(
                    replace(self.session, work=work, recoveries=rests),
                    [self.performance],
                )
            )

    def test_priority_of_long_easy_activation_test_and_race(self):
        match = infer_specific(self.session, [self.performance])
        for title, category in (
            ("sortie longue", Category.LONG_INTERVALS),
            ("j 1", Category.ACTIVATION),
            ("test", Category.TEST),
        ):
            result = classify(
                replace(self.session, title=title, minutes=80),
                390,
                specific_match=match,
            )
            self.assertEqual(result.category, category)
        self.assertNotEqual(
            classify(
                replace(self.session, title="ef"), 390, specific_match=match
            ).category,
            Category.SPECIFIC_5K,
        )
        self.assertEqual(
            classify(self.session, 390, race=True, specific_match=match).category,
            Category.RACE,
        )

    def test_references_use_measured_test_effort_not_total_session(self):
        test = replace(
            self.session, title="test 5 km", work=(Work(1330, 5000),), recoveries=()
        )
        self.assertEqual(
            performance_history([test]), [Performance("run", self.day, 5000, 1330)]
        )
        self.assertEqual(performance_history([self.session]), [])
        self.assertEqual(performance_history([replace(test, title="trail test")]), [])
        self.assertEqual(
            performance_history([replace(test, work=(Work(360, 1500),))]), []
        )

    def test_same_relative_workout_for_a_slower_runner(self):
        reference = replace(self.performance, seconds=1800)
        session = replace(self.session, work=(Work(432, 1200),) * 4)
        self.assertEqual(infer_specific(session, [reference]).category, "specific/5k")

    def test_short_faster_repetitions_remain_speed(self):
        speed = replace(self.session, work=(Work(202, 800),) * 6, recoveries=(120,) * 5)
        match = infer_specific(speed, [self.performance])
        self.assertIsNone(match)
        self.assertEqual(
            classify(speed, 390, specific_match=match).category, Category.SPEED
        )
        # Distance alone does not decide: 800 m at demonstrated 5 km pace can be specific.
        at_race_pace = replace(speed, work=(Work(212.8, 800),) * 6)
        self.assertEqual(
            infer_specific(at_race_pace, [self.performance]).category, "specific/5k"
        )
        long_reps = replace(
            self.session, work=(Work(246, 1000),) * 5, recoveries=(120,) * 4
        )
        self.assertEqual(
            infer_specific(long_reps, [self.performance]).category, "specific/5k"
        )


if __name__ == "__main__":
    unittest.main()
