import unittest
from dataclasses import replace
from datetime import date, timedelta

from run.classification import Session, Work, Category, classify
from run.events import Event
from run.preparation import infer_preparation


class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.day = date(2026, 10, 14)
        self.session = Session(
            "candidate",
            self.day,
            "",
            "",
            58,
            10,
            (Work(900, 3000),) * 2,
            True,
            (360,),
            "distance",
        )
        self.events = [Event("2026-10-25", "race", 42.195, "Example marathon")]
        self.anchors = [
            replace(
                self.session,
                identity=str(i),
                day=self.day - timedelta(days=i * 7),
                title="sortie longue",
                minutes=120,
                km=20,
                work=(Work(1200, 4000),) * 2,
            )
            for i in (1, 2)
        ]
        self.easy = {a.identity: 380 for a in self.anchors}

    def infer(self, **kwargs):
        return infer_preparation(
            kwargs.pop("session", self.session),
            kwargs.pop("sessions", self.anchors),
            kwargs.pop("events", self.events),
            self.easy,
            **kwargs,
        )

    def test_calendar_and_prior_long_work_support_marathon(self):
        match = self.infer()
        self.assertEqual(match.category, "specific/marathon")
        self.assertEqual(match.reference_pace, 300)
        self.assertEqual(len(match.references), 2)
        self.assertEqual(
            classify(self.session, 380, preparation_match=match).category,
            Category.SPECIFIC_MARATHON,
        )

    def test_reference_horizon_includes_day_60_and_excludes_day_61(self):
        anchors = [
            replace(self.anchors[0], day=self.day - timedelta(days=60)),
            replace(self.anchors[1], day=self.day - timedelta(days=59)),
        ]
        self.assertIsNotNone(self.infer(sessions=anchors))
        anchors[0] = replace(anchors[0], day=self.day - timedelta(days=61))
        self.assertIsNone(self.infer(sessions=anchors))

    def test_no_calendar_single_day_or_future_training(self):
        self.assertIsNone(self.infer(events=[]))
        self.assertIsNone(self.infer(sessions=self.anchors[:1]))
        future = replace(self.anchors[1], day=self.day + timedelta(days=1))
        self.assertIsNone(self.infer(sessions=[self.anchors[0], future]))
        same_day = replace(self.anchors[1], day=self.anchors[0].day)
        self.assertIsNone(self.infer(sessions=[self.anchors[0], same_day]))
        self.assertIsNone(
            self.infer(session=replace(self.session, day=date(2026, 10, 26)))
        )

    def test_threshold_speed_easy_and_long_priority(self):
        match = self.infer()
        for title, expected in [
            ("seuil", Category.THRESHOLD),
            ("vma", Category.SPEED),
            ("sortie longue", Category.LONG_INTERVALS),
        ]:
            s = replace(
                self.session,
                title=title,
                minutes=90 if title == "sortie longue" else 58,
            )
            self.assertEqual(
                classify(s, 380, preparation_match=match).category, expected
            )
        easy = replace(self.session, title="ef", work=(), recorded=False)
        self.assertEqual(
            classify(easy, 380, preparation_match=match).category, Category.EASY
        )

    def test_wrong_pace_short_repetitions_and_conflicting_events(self):
        fast = replace(self.session, work=(Work(750, 3000),) * 2)
        self.assertIsNone(self.infer(session=fast))
        short = replace(self.session, work=(Work(180, 600),) * 8)
        self.assertIsNone(self.infer(session=short))
        half = Event("2026-10-20", "race", 21.0975, "Half marathon")
        self.assertIsNone(self.infer(events=self.events + [half]))
        self.assertIsNone(self.infer(events=[replace(self.events[0], type="test")]))
        self.assertIsNone(
            self.infer(events=[replace(self.events[0], name="Trail marathon")])
        )

    def test_excluded_events_and_easy_long_runs_are_not_anchors(self):
        self.assertIsNone(self.infer(excluded={"1"}))
        self.assertIsNone(
            self.infer(
                sessions=[replace(a, work=(Work(3000, 8000),)) for a in self.anchors]
            )
        )

    def test_half_marathon_and_different_runner_pace(self):
        runner = replace(self.session, work=(Work(1080, 3000),) * 2)
        anchors = [replace(a, work=(Work(1440, 4000),) * 2) for a in self.anchors]
        self.easy = {a.identity: 460 for a in anchors}
        match = self.infer(
            session=runner,
            sessions=anchors,
            events=[Event("2026-10-25", "race", 21.0975, "Example half")],
        )
        self.assertEqual(match.category, "specific/half_marathon")
        self.assertEqual(match.reference_pace, 360)


if __name__ == "__main__":
    unittest.main()
