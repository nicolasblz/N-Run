import unittest
from pathlib import Path
from datetime import date
from run.analysis import Analytics
from run.session_labels import clock
from run.effort_selection import eligible_intervals, clip_points
from run.tables import Track


class SiteTests(unittest.TestCase):
    def test_max_heart_rate_requires_corroboration_on_another_day(self):
        a = Analytics.__new__(Analytics)
        a.sessions = [
            dict(date="2026-08-01", status="ok", max_heart_rate_bpm=230),
            dict(date="2026-08-01", status="ok", max_heart_rate_bpm=229),
            dict(date="2026-08-02", status="ok", max_heart_rate_bpm=207),
            dict(date="2026-08-03", status="ok", max_heart_rate_bpm=205),
            dict(date="2026-08-04", status="error", max_heart_rate_bpm=230),
        ]
        self.assertEqual(a.max_heart_rate_bpm, 207)

    def test_dashboard_compares_same_calendar_date_one_year_earlier(self):
        from unittest.mock import patch

        a = Analytics.__new__(Analytics)
        a.sessions = [dict(date="2024-02-29", status="ok")]
        a.windows = []
        with (
            patch.object(a, "overview", return_value={}),
            patch("run.analysis.fit_day", return_value={}) as fit,
            patch("run.analysis.summarize", return_value={}),
        ):
            a.dashboard()
        self.assertEqual(
            [c.args[1] for c in fit.call_args_list],
            [date(2023, 2, 28), date(2024, 2, 29)],
        )

    def test_both_buttons_have_post_routes_and_status_advertises_support(self):
        import tempfile
        from unittest.mock import patch, Mock
        from run.web import serve

        captured = []

        def server(address, handler):
            captured.append(handler)
            return Mock()

        with (
            tempfile.TemporaryDirectory() as temp,
            patch("run.web.ThreadingHTTPServer", side_effect=server),
            patch("run.web.SyncJobs") as jobs,
        ):
            jobs.return_value.status.return_value = {"status": "idle"}
            jobs.return_value.start.return_value = {"status": "running"}
            serve(Path(temp), 8765)
            handler = object.__new__(captured[0])
            handler.headers = {
                "Host": "127.0.0.1:8765",
                "Origin": "http://127.0.0.1:8765",
            }
            handler.send = Mock()
            for path, action in [
                ("/api/sync/activities", "sync-activities"),
                ("/api/sync/weather", "sync-weather"),
                ("/api/sync/temperatures", "sync-temperatures"),
            ]:
                handler.path = path
                handler.do_POST()
                jobs.return_value.start.assert_called_with(action)
                handler.send.assert_called_with({"status": "running"}, 202)
            handler.path = "/api/sync/status"
            handler.do_GET()
            handler.send.assert_called_with({"status": "idle", "sync_api_version": 1})

    def test_progress_cache_reuse_corruption_and_generation_change(self):
        import json
        import tempfile
        from threading import Lock
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "data"
            directory.mkdir()

            def analytics(generation):
                (directory / "manifest.json").write_text(
                    json.dumps({"generation": generation})
                )
                a = Analytics.__new__(Analytics)
                a.directory = directory
                a.generation = generation
                a.sessions = [dict(date="2026-01-01", status="ok", session_id="s")]
                a.windows = []
                a._progress_lock = Lock()
                return a

            first = analytics("a").progress()
            with patch(
                "run.analysis.fit_day",
                side_effect=AssertionError("must reuse cache"),
            ):
                self.assertEqual(analytics("a").progress(), first)
            cache = directory.parent / ".run/progress-cache.json"
            cached = json.loads(cache.read_text())
            cached["payload"]["as_of"] = "corrupted"
            cache.write_text(json.dumps(cached))
            self.assertEqual(analytics("a").progress()["as_of"], "2026-01-01")
            old = json.loads(cache.read_text())["key"]
            analytics("b").progress()
            self.assertNotEqual(old, json.loads(cache.read_text())["key"])

    def test_rollover(self):
        self.assertEqual(clock(59.6), "1:00")
        self.assertEqual(clock(3599.6), "1:00:00")

    def test_trailing_average_uses_zeros_and_no_future(self):
        a = Analytics.__new__(Analytics)
        a.sessions = [
            dict(
                status="ok",
                date=d,
                distance_m=k * 1000,
                timer_s=3600,
                category="easy/easy_run",
            )
            for d, k in [("2026-01-01", 30), ("2026-01-31", 60)]
        ]
        r = a.overview()["trend"]
        self.assertEqual(r[0]["km_per_week"], 7)
        self.assertEqual(r[29]["km_per_week"], 7)
        self.assertEqual(r[30]["km_per_week"], 14)

    def test_easy_and_short_repetitions_excluded(self):
        s = dict(status="ok", category="easy/base", date="2026-01-30")
        work = [dict(role="work", start_s=0, end_s=60)]
        self.assertEqual(eligible_intervals(s, work, []), [])
        s["category"] = "threshold"
        self.assertEqual(eligible_intervals(s, work, []), work)
        # Each block is searched separately; 2 x 3 km cannot yield 5 km.
        p = [
            dict(elapsed_s=i, valid_duration_s=1, distance_increment_m=5, speed_mps=5)
            for i in range(1, 601)
        ]
        self.assertIsNone(Track(p).best("distance", 5000))
        self.assertIsNotNone(Track(p).best("distance", 1000))

    def test_clip_finds_valid_alternative(self):
        p = [
            dict(
                elapsed_s=i,
                valid_duration_s=1,
                distance_increment_m=5 if i <= 600 else 4,
                speed_mps=5,
            )
            for i in range(1, 2101)
        ]
        valid = Track(clip_points(p, 600, 2100)).best("distance", 5000)
        self.assertIsNotNone(valid)
        self.assertGreaterEqual(valid["start_s"], 600)
        self.assertAlmostEqual(valid["duration_s"], 1250)

    def test_long_easy_requires_relative_effort(self):
        history = [
            dict(
                status="ok",
                category="easy/easy_run",
                date=f"2026-01-{day:02d}",
                measured_distance_m=6000,
                measured_s=2400,
                avg_heart_rate_bpm=150,
            )
            for day in (10, 15, 20)
        ]
        s = dict(status="ok", category="long/steady", date="2026-01-30")
        easy = dict(role="steady", speed_mps=2.6, avg_heart_rate_bpm=152)
        hard = dict(role="steady", speed_mps=3.1, avg_heart_rate_bpm=170)
        self.assertEqual(eligible_intervals(s, [easy], history), [])
        self.assertEqual(eligible_intervals(s, [hard], history), [hard])

    def test_removed_modules(self):
        html = Path("src/run/static/index.html").read_text(encoding="utf-8")
        self.assertNotIn('data-view="performance"', html)
        self.assertNotIn("plan-form", html)
        self.assertNotIn("comparison", html)
        self.assertNotIn("Inverted from", html)
        self.assertNotIn("estimates require", html)


    def test_short_records_include_speed_sessions_from_existing_best_efforts(self):
        from unittest.mock import patch
        a=Analytics.__new__(Analytics)
        a.directory=Path("data")
        a.sessions=[dict(session_id="speed",status="ok",date="2026-12-01",description="10 x 400 m"),
                    dict(session_id="bad",status="error")]
        a.intervals=[]
        a.efforts=[dict(session_id="speed",target_unit="distance",target_value=400,duration_s=70),
                   dict(session_id="speed",target_unit="distance",target_value=1000,duration_s=210),
                   dict(session_id="bad",target_unit="distance",target_value=400,duration_s=10)]
        long_record=dict(session_id="race",target_unit="distance",target_value=5000,duration_s=1200)
        with patch("run.effort_selection.select_efforts",return_value=[long_record]) as select:
            records=a.selected_efforts()
            self.assertEqual(len(records),3)
            self.assertIn(long_record,records)
            self.assertEqual(records[1]["date"],"2026-12-01")
            self.assertEqual(records[1]["target_value"],400)
            self.assertIs(records,a.selected_efforts())
            select.assert_called_once()
