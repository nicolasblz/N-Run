from dataclasses import replace
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from run.classification import Category, Session, Work, classify, easy_references, make_session
from run.classify_run import (
    publication_lock,
    publish_classification,
    rename_directory,
)
from unittest.mock import Mock, patch


class ClassificationTests(unittest.TestCase):
    def test_sprint_requires_repeated_fast_work_and_long_rests(self):
        from run.recorded import active_step
        from run.models import Block

        step = {"duration_type": "distance", "duration_distance": 60}
        block = Block(0, 9, 60, 9, 60 / 9, 0)
        self.assertTrue(active_step(step, "active", block))
        self.assertFalse(active_step(step, "active", replace(block, distance=35)))
        sprint = replace(self.session, work=(Work(9, 60),) * 6, recoveries=(240,) * 5)
        self.assertEqual(classify(sprint, 380).category, Category.SPRINT)
        for variant in (
            replace(sprint, work=(Work(9, 60),) * 2, recoveries=(18,)),
            replace(sprint, work=(Work(32, 200),) * 4, recoveries=(60, 64, 90)),
            replace(sprint, work=(Work(32, 200),) * 5, recoveries=(90,) * 4),
            replace(sprint, work=(Work(48, 299),) * 5, recoveries=(96,) * 4),
            replace(sprint, work=(Work(10, 60), Work(12, 72), Work(30, 90)),
                    recoveries=(20, 28)),
        ):
            self.assertEqual(classify(variant, 380).category, Category.SPRINT)
        for variant in (
            replace(sprint, recoveries=(17.9,) * 5),
            replace(sprint, recoveries=()),
            replace(sprint, work=(Work(12, 60),) * 6),
            replace(sprint, work=(Work(48, 300),) * 5, recoveries=(96,) * 4),
            replace(sprint, work=(Work(14, 60),) * 6),
            replace(sprint, title="activation"),
            self.session,
        ):
            self.assertNotEqual(classify(variant, 380).category, Category.SPRINT)

    def setUp(self):
        self.session = Session(
            "240201_1/run.fit",
            date(2024, 2, 1),
            "",
            "",
            44,
            7.3,
            (Work(30, 133),) * 6,
            True,
        )

    def test_reference_fallback_never_leaks_into_preparation(self):
        def run(offset, pace):
            return replace(
                self.session, identity=str(offset), title="easy run", recorded=False,
                day=self.session.day + timedelta(days=offset), minutes=40, km=2400 / pace,
            )

        sessions = [run(0, 500), run(-84, 300), run(-3, 320), run(-1, 340),
                    run(84, 360), run(-85, 200), run(85, 450)]
        nearby, prior = easy_references(sessions)
        self.assertAlmostEqual(nearby["0"], 330)
        self.assertIsNone(prior["0"])
        nearby, prior = easy_references(sessions + [run(-2, 310)])
        self.assertAlmostEqual(prior["0"], 315)
        self.assertEqual(nearby["0"], prior["0"])

    def test_race_and_test_take_priority_over_work(self):
        session = replace(self.session, title="test vma")
        self.assertEqual(classify(session, 380).category, Category.TEST)
        self.assertEqual(classify(session, 380, race=True).category, Category.RACE)

    def test_recorded_short_repetitions_can_be_speed(self):
        completed = replace(
            self.session, planned_repetitions=6, observed_repetitions=6
        )
        self.assertEqual(classify(completed, 380).category, Category.SPEED)
        self.assertEqual(classify(self.session, 380).category, Category.SPEED)
        activation = replace(self.session, title="j 1 race")
        self.assertEqual(classify(activation, 380).category, Category.ACTIVATION)

    def test_cut_short_program_with_easy_remainder(self):
        session = replace(
            self.session,
            title="footing",
            minutes=48.3,
            km=7.7115,
            work=(Work(77, 300),) * 3 + (Work(122, 300), Work(45, 104)),
            planned_repetitions=18,
            observed_repetitions=3,
        )
        self.assertEqual(classify(session, 391).category, Category.EASY)
        for changes in (
            {"planned_repetitions": None},
            {"planned_repetitions": 9},
            {"km": 8.5},
            {"work": (Work(100, 400),) * 3},
        ):
            with self.subTest(changes=changes):
                result = classify(replace(session, **changes), 391)
                self.assertNotEqual(result.rule, "cut_short_interval_workout")

    def test_long_run_priority_and_unreliable_speed_blocks(self):
        session = replace(
            self.session,
            title="sortie longue",
            minutes=120,
            km=22,
            work=(Work(1000, 3400),) * 3,
        )
        self.assertEqual(classify(session, 380).category, Category.LONG_INTERVALS)
        mostly_continuous = replace(session, work=(Work(6800, 20500),), recorded=False)
        self.assertEqual(
            classify(mostly_continuous, 380).category, Category.LONG_STEADY
        )

    def test_long_run_starts_at_seventy_minutes(self):
        session = replace(
            self.session,
            title="sortie longue",
            minutes=70,
            km=9,
            work=(),
            recorded=False,
        )
        self.assertEqual(classify(session, 380).category, Category.LONG_STEADY)
        shorter = replace(session, minutes=70 - 1 / 60, km=19)
        self.assertNotIn(
            classify(shorter, 380).category,
            (Category.LONG_STEADY, Category.LONG_INTERVALS),
        )
        self.assertEqual(classify(session, 380, race=True).category, Category.RACE)

    def test_quality_workouts_are_not_long_runs_just_because_of_duration(self):
        speed = replace(self.session, minutes=75, km=14)
        threshold = replace(speed, work=(Work(300, 1200),) * 8)
        specific = replace(threshold, title="spe 10 km")
        for session, expected in (
            (speed, Category.SPEED),
            (threshold, Category.THRESHOLD),
            (specific, Category.SPECIFIC_10K),
        ):
            with self.subTest(expected=expected):
                self.assertEqual(classify(session, 380).category, expected)

    def test_short_declared_long_run_can_be_base(self):
        session = replace(
            self.session,
            title="sortie longue",
            minutes=67,
            km=12.29,
            work=(),
            recorded=False,
        )
        self.assertEqual(classify(session, 380).category, Category.BASE)

    def test_specific_requires_executed_work(self):
        session = replace(self.session, title="spe 10 km", work=(Work(480, 2000),) * 3)
        self.assertEqual(classify(session, 380).category, Category.SPECIFIC_10K)
        easy = replace(
            session, title="ef", program="spe 10 km", work=(), recorded=False
        )
        self.assertEqual(classify(easy, 380).category, Category.EASY)

    def test_title_prefix_and_days_after_race(self):
        description = {
            "identity": self.session.identity,
            "timer_seconds": 2400,
            "distance_m": 6200,
            "pattern": {"efforts": []},
        }
        for title, expected in (
            ("J−1 - Course", Category.ACTIVATION),
            ("J+1 - Récupération", Category.EASY),
            ("Seuil - 3 x 10 min", Category.THRESHOLD),
        ):
            with self.subTest(title=title):
                session = make_session(description, {"name": title})
                self.assertEqual(classify(session, 380).category, expected)

    def test_activation_context_from_fit_without_history(self):
        description = {
            "identity": self.session.identity,
            "timer_seconds": 2400,
            "distance_m": 6200,
            "pattern": {"efforts": []},
            "label_source": "matched_program",
            "program": {"names": ["J-1 Marathon de Printemps"]},
        }
        self.assertEqual(
            classify(make_session(description, {}), 380).category, Category.ACTIVATION
        )
        description["label_source"] = "signal"
        self.assertEqual(
            classify(make_session(description, {}), 380).category, Category.EASY
        )

    def test_publication_lock_releases_when_writer_exits(self):
        with TemporaryDirectory() as temporary:
            lock = Path(temporary) / "classification.lock"
            with publication_lock(lock):
                with self.assertRaisesRegex(ValueError, "lock is unavailable"):
                    with publication_lock(lock):
                        self.fail("A second writer acquired the publication lock")
            with publication_lock(lock):
                self.assertTrue(lock.is_file())

    def test_rename_retries_transient_windows_error(self):
        source = Mock(spec=Path)
        busy = PermissionError("Sharing violation")
        busy.winerror = 32
        source.rename.side_effect = [busy, None]
        with patch("run.classify_run.sleep") as wait:
            rename_directory(source, Path("categorized"))
        self.assertEqual(source.rename.call_count, 2)
        wait.assert_called_once()

    def test_publish_rejects_stale_source_before_replacing_output(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "uncategorized/240201_1/run.fit"
            source.parent.mkdir(parents=True)
            source.write_bytes(b"original")
            key = "240201_1/run.fit"
            row = {
                "source": key,
                "destination": "speed/" + key,
                "category": "speed",
                "source_sha256": sha256(b"original").hexdigest(),
                "source_size": 8,
            }
            manifest = {"activities": [row]}
            publish_classification(root, manifest, {key: source})
            original = (root / "categorized/manifest.json").read_bytes()
            source.write_bytes(b"modified")
            with self.assertRaisesRegex(ValueError, "differs from its description"):
                publish_classification(root, manifest, {key: source})
            self.assertEqual(
                (root / "categorized/manifest.json").read_bytes(), original
            )
            self.assertEqual(
                (root / "categorized/speed" / key).read_bytes(), b"original"
            )

            workspace = root / ".run"
            (root / "categorized").rename(workspace / "classified-previous")
            (workspace / "classified-next").mkdir()
            with self.assertRaisesRegex(ValueError, "differs from its description"):
                publish_classification(root, manifest, {key: source})
            self.assertEqual(
                (root / "categorized/manifest.json").read_bytes(), original
            )
            self.assertEqual(
                (root / "categorized/speed" / key).read_bytes(), b"original"
            )
            self.assertFalse((workspace / "classified-next").exists())
            self.assertFalse((workspace / "classified-previous").exists())
