import csv
import json
import tempfile
import unittest
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch

from run.export_data import initialize_empty
from run.hr_score import (
    band_score,
    dataset_generation,
    pace_band,
    score_all_time,
    score_history,
    session_bands,
    session_score,
)
from run.tables import SCHEMAS
from run.web import serve


def window(start, hr, pace=300, chain=0):
    return dict(
        session_id="run",
        chain_id=chain,
        start_s=start,
        end_s=start + 20,
        duration_s=20,
        distance_m=20000 / pace,
        avg_heart_rate_bpm=hr,
    )


def passage(role, start, end, chain=0):
    return dict(role=role, start_s=start, end_s=end, chain_id=chain)


class HeartRateScoreTests(unittest.TestCase):
    def test_pace_bands_have_half_open_boundaries(self):
        self.assertEqual(
            [pace_band(20, 20000 / p) for p in (292.49, 292.5, 307.49, 307.5)],
            ["285", "300", "300", "315"],
        )

    def test_work_windows_must_fit_one_repetition_before_overlap_selection(self):
        intervals = [
            passage("warm_up", 0, 310),
            passage("work", 310, 355),
            passage("recovery", 355, 400),
            passage("work", 400, 445, chain=1),
        ]
        windows = [
            window(300, 140),
            window(310, 170),
            window(311, 150),
            window(330, 176, pace=315),
            window(340, 120),
            window(360, 110),
            window(400, 180, chain=1),
        ]
        for category in ("threshold", "specific/10k", "long/intervals", "speed"):
            self.assertEqual(
                session_bands(category, intervals, windows),
                {"300": [40, 175], "315": [20, 176]},
            )
        self.assertEqual(session_bands("threshold", [], windows), {})
        self.assertEqual(
            session_bands("easy/easy_run", intervals, windows),
            {"300": [60, 140], "315": [20, 176]},
        )

    def test_declared_test_excludes_running_around_the_timed_effort(self):
        steady = [passage("steady", 0, 600)]
        windows = [window(t, bpm) for t, bpm in ((300, 150), (320, 180), (340, 160))]
        self.assertEqual(
            session_bands(
                "performance/test", steady, windows, dict(start_s=310, end_s=350)
            ),
            {"300": [20, 180]},
        )
        self.assertEqual(session_bands("performance/test", steady, windows), {})
        self.assertEqual(
            session_bands("performance/race", steady, windows), {"300": [60, 160]}
        )

    def test_rank_with_ties_and_record_bonus(self):
        reference = [(150, 1), (150, 2), (154, 1), (154, 2), (158, 1), (158, 2)]
        self.assertEqual(
            [band_score(hr, reference) for hr in (158, 154, 150)], [0, 50, 100]
        )
        self.assertAlmostEqual(band_score(149, reference), 100 + 50 / 6)
        self.assertEqual(band_score(160, reference), 0)
        self.assertEqual(band_score(150, [(150, 1)] * 20), 50)
        self.assertEqual(band_score(149, [(150, 1)] * 20), 100 + 50 / 3)

    def test_reference_weight_shifts_the_rank_towards_longer_sessions(self):
        reference = [(150, 1), (154, 1), (158, 1), (162, 1), (166, 1)]
        self.assertEqual(band_score(158, reference), 50)
        reference[1] = (154, 2)
        self.assertEqual(band_score(158, reference), 40)

    def test_duration_weighting_and_coverage_thresholds(self):
        history = {"300": [(150, 1)] * 5, "315": [(160, 1)] * 5, "330": [(170, 2)] * 4}
        self.assertEqual(
            session_score({"300": [120, 150], "315": [60, 160.1]}, history), 33
        )
        self.assertEqual(session_score({"300": [180, 151]}, history), 0)
        self.assertIsNone(session_score({"300": [160, 150]}, history))
        self.assertIsNone(session_score({"300": [180, 150], "330": [80, 170]}, history))
        self.assertEqual(
            session_score({"300": [210, 150], "330": [90, 170]}, history), 50
        )

    def test_prior_session_weight_is_capped_and_same_day_is_excluded(self):
        dates = {
            str(i): (date(2025, 1, 1) + timedelta(days=10 * i)).isoformat()
            for i in range(4)
        }
        summaries = {
            str(i): {"300": [2700 if i == 0 else 60, 150 + i]} for i in range(4)
        }
        dates.update(
            short="2025-08-01",
            fifth="2026-01-01",
            peer="2026-01-01",
            next="2026-01-02",
        )
        summaries.update(
            short={"300": [40, 120]},
            fifth={"300": [60, 154]},
            peer={"300": [180, 152]},
            next={"300": [180, 152]},
        )
        scores = score_history(dates, summaries)
        self.assertIsNone(scores["fifth"])
        self.assertIsNone(scores["peer"])
        self.assertEqual(scores["next"], 46)
        self.assertEqual(
            scores, score_history(dict(reversed(list(dates.items()))), summaries)
        )
        summaries["0"]["300"] = [240, 150]
        self.assertEqual(scores, score_history(dates, summaries))
        summaries["0"]["300"] = [60, 150]
        self.assertEqual(score_history(dates, summaries)["next"], 50)
        summaries["0"]["300"] = [240, 150]
        del dates["fifth"]
        self.assertEqual(score_history(dates, summaries)["next"], 36)
        del dates["peer"]
        self.assertIsNone(score_history(dates, summaries)["next"])

    def test_all_time_score_uses_the_same_reference_even_for_first_session(self):
        summaries = {
            str(i): {"300": [180, hr]} for i, hr in enumerate((170, 160, 165, 175, 180))
        }
        dates = {sid: f"2026-01-0{int(sid) + 1}" for sid in summaries}
        self.assertTrue(
            all(score is None for score in score_history(dates, summaries).values())
        )
        self.assertEqual(
            score_all_time(summaries), {"0": 50, "1": 100, "2": 75, "3": 25, "4": 0}
        )
        summaries["later"] = {"300": [180, 150]}
        self.assertEqual(score_all_time(summaries)["0"], 40)
        self.assertEqual(score_all_time(summaries)["later"], 100)

    def test_session_api_serves_both_scores_and_reads_legacy_progress_scores(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize_empty(root)
            sessions = root / "data/sessions.csv"
            with sessions.open("a", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=SCHEMAS["sessions"])
                for sid in ("zero", "missing"):
                    writer.writerow(
                        dict(session_id=sid, date="2026-01-01", status="ok")
                    )
            manifest_path = root / "data/manifest.json"
            manifest = json.loads(manifest_path.read_bytes())
            manifest["hashes"]["sessions"] = sha256(sessions.read_bytes()).hexdigest()
            manifest["hr_scores"] = {"zero": 0, "missing": None}
            manifest["hr_progress_scores"] = {"zero": None, "missing": 12}
            manifest["generation"] = dataset_generation(manifest)
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            with patch("run.web.ThreadingHTTPServer") as server:
                serve(root)
                handler = object.__new__(server.call_args.args[1])
                handler.headers = {"Host": "127.0.0.1:8765"}
                handler.send = Mock()
                with patch("run.analysis.Analytics.dashboard", return_value={}):
                    handler.path = "/api/dashboard"
                    handler.do_GET()
                    for key in ("hr_scores", "hr_progress_scores"):
                        self.assertEqual(
                            handler.send.call_args.args[0][key], manifest[key]
                        )
                for sid, expected in manifest["hr_scores"].items():
                    handler.path = f"/api/session/{sid}"
                    handler.do_GET()
                    response = handler.send.call_args.args[0]
                    self.assertIs(response["session"]["hr_score"], expected)
                    self.assertEqual(
                        response["session"]["hr_progress_score"],
                        manifest["hr_progress_scores"][sid],
                    )
                del manifest["hr_progress_scores"]
                manifest["generation"] = dataset_generation(manifest)
                manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
                handler.path = "/api/session/zero"
                handler.do_GET()
                response = handler.send.call_args.args[0]
                self.assertIsNone(response["session"]["hr_score"])
                self.assertEqual(response["session"]["hr_progress_score"], 0)


class WorkoutContextScoreTests(unittest.TestCase):
    def test_sprints_use_normal_heart_rate_support_rules(self):
        from run.hr_score import score_workouts

        sessions = [
            dict(session_id=str(i), category="sprint", status="ok",
                 timer_s=1200, date=f"2026-01-{i+1:02d}")
            for i in range(10)
        ]
        bands = {str(i): {"180": (200, 175 + i)} for i in range(10)}
        intervals = [
            dict(session_id=s["session_id"], role="work", series_index=1,
                 repetition_index=i, duration_s=40, distance_m=220)
            for s in sessions for i in range(5)
        ]
        result = score_workouts(sessions, intervals, bands)
        self.assertIsNotNone(result["hr_scores"]["0"])
        self.assertIsNone(result["hr_progress_scores"]["0"])
        self.assertIsNotNone(result["hr_progress_scores"]["9"])
        for scores in score_workouts(sessions, intervals, {}).values():
            self.assertEqual(scores, dict.fromkeys(bands))

    def fixtures(self):
        sessions, intervals, bands = [], [], {}
        for kind, repetitions, duration, base in (
            ("short", 12, 30, 170),
            ("long", 2, 180, 190),
        ):
            for index in range(6):
                sid = f"{kind}{index}"
                sessions.append(
                    dict(
                        session_id=sid,
                        date=f"2026-01-{index + 1:02d}",
                        category="speed",
                        status="ok",
                        timer_s=720,
                        distance_m=2000,
                    )
                )
                bands[sid] = {"240": [360, base + index]}
                for rep in range(repetitions):
                    intervals.append(
                        dict(
                            session_id=sid,
                            role="work",
                            series_index=1,
                            repetition_index=rep + 1,
                            duration_s=duration,
                            distance_m=duration * 4,
                        )
                    )
                intervals.append(dict(session_id=sid, role="recovery", duration_s=360))
        return sessions, intervals, bands

    def test_long_repetitions_do_not_inflate_short_repetition_scores(self):
        from run.hr_score import score_workouts

        sessions, intervals, bands = self.fixtures()
        result = score_workouts(sessions, intervals, bands)
        legacy = score_all_time(bands)
        self.assertLess(result["hr_scores"]["short3"], legacy["short3"])
        changed = {
            sid: {band: [seconds, hr + 40] for band, (seconds, hr) in rows.items()}
            if sid.startswith("long")
            else rows
            for sid, rows in bands.items()
        }
        after = score_workouts(sessions, intervals, changed)
        for sid in (f"short{i}" for i in range(6)):
            self.assertEqual(result["hr_scores"][sid], after["hr_scores"][sid])

    def test_easy_runs_keep_both_hr_scores(self):
        from run.hr_score import score_workouts

        sessions, intervals, bands = self.fixtures()
        intervals = []
        for session in sessions:
            session["category"] = "long/steady"
        before = score_workouts(sessions, intervals, bands)
        for category in (
            "easy/easy_run",
            "easy/base",
            "easy/warm_up",
            "easy/activation",
        ):
            with self.subTest(category=category):
                sessions[0]["category"] = category
                after = score_workouts(sessions, intervals, bands)
                for name in ("hr_scores", "hr_progress_scores"):
                    self.assertEqual(after[name]["short0"], before[name]["short0"])
                    for session in sessions[1:]:
                        sid = session["session_id"]
                        self.assertEqual(after[name][sid], before[name][sid])

    def test_progress_has_no_future_or_same_day_references(self):
        from run.hr_score import score_workouts

        sessions, intervals, bands = self.fixtures()
        old = score_workouts(sessions[:5], intervals, bands)["hr_progress_scores"]
        new = score_workouts(sessions, intervals, bands)["hr_progress_scores"]
        for sid, value in old.items():
            self.assertEqual(new[sid], value)
        self.assertIsNone(new["short0"])
        self.assertIsNone(new["short2"])
        self.assertIsNotNone(new["short3"])
        self.assertIsNotNone(new["short5"])


class RepetitionSimilarityTests(unittest.TestCase):
    def test_repetition_weight_decreases_gradually_without_a_25_percent_cutoff(self):
        from run.hr_score import REPETITION_TOLERANCE_SCALE
        from run.performance_score import reference_weight

        target = dict(seconds=900, repetition=70, recovery=0.8)
        weights = []
        for distance in (300, 375, 400, 500, 600):
            other = dict(target, repetition=70 * distance / 300)
            weight = reference_weight(
                target,
                other,
                tolerance_scale=1.5,
                repetition_tolerance_scale=REPETITION_TOLERANCE_SCALE,
            )
            self.assertGreater(weight, 0)
            self.assertLessEqual(
                weight, reference_weight(target, other, tolerance_scale=1.5)
            )
            weights.append(weight)
        self.assertEqual(weights[0], 1)
        self.assertEqual(weights, sorted(weights, reverse=True))
        self.assertGreater(weights[1], weights[2])


class FlexibleContextTests(unittest.TestCase):
    def test_hr_duration_range_is_wider_than_performance_range(self):
        from run.hr_score import CONTEXT_MAX_DURATION_RATIO, CONTEXT_TOLERANCE_SCALE
        from run.performance_score import reference_weight

        target = dict(seconds=1200, repetition=None, recovery=None)
        other = dict(target, seconds=3000)
        self.assertEqual(reference_weight(target, other), 0)
        self.assertGreater(
            reference_weight(
                target,
                other,
                tolerance_scale=CONTEXT_TOLERANCE_SCALE,
                max_duration_ratio=CONTEXT_MAX_DURATION_RATIO,
            ),
            0,
        )
        self.assertEqual(
            reference_weight(
                target,
                dict(other, seconds=3700),
                max_duration_ratio=CONTEXT_MAX_DURATION_RATIO,
            ),
            0,
        )


class HeartRateCeilingTests(unittest.TestCase):
    def test_short_band_record_cannot_push_all_time_score_above_100(self):
        from run.hr_score import score_workouts

        sessions = [
            dict(
                session_id=str(i),
                date=f"2026-01-{i + 1:02d}",
                status="ok",
                category="long/steady",
                timer_s=1800,
                distance_m=5000,
            )
            for i in range(6)
        ]
        bands = {str(i): {"300": [180, 160], "315": [60, 180]} for i in range(5)}
        bands["5"] = {"300": [180, 150], "315": [20, 100]}
        scores = score_workouts(sessions, [], bands)
        self.assertEqual(scores["hr_scores"]["5"], 100)
        self.assertGreater(scores["hr_progress_scores"]["5"], 100)
        self.assertEqual(score_all_time(bands)["5"], 100)
        self.assertTrue(
            all(
                value is None or 0 <= value <= 100
                for value in scores["hr_scores"].values()
            )
        )

    def test_all_time_caps_each_band_before_averaging(self):
        history = {
            "300": [(hr, 1) for hr in (150, 152, 154, 156, 158)],
            "315": [(hr, 1) for hr in (176, 178, 180, 182, 184)],
        }
        bands = {"300": [180, 154], "315": [20, 100]}
        self.assertEqual(session_score(bands, history, maximum=100), 55)
        self.assertGreater(session_score(bands, history), 100)
