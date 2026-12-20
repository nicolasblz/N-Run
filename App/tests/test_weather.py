import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit

from run.weather import (
    WeatherClient,
    mean_weather,
    session_location,
    daily_weather,
)


class WeatherTests(unittest.TestCase):
    def test_weather_sync_updates_legacy_sessions_and_api_without_refitting(self):
        import csv
        from dataclasses import asdict
        from hashlib import sha256
        from run.analysis import Analytics
        from run.hr_score import dataset_generation
        from run.progress_settings import SETTINGS
        from run.sync_jobs import SyncJobs
        from run.tables import SCHEMAS
        from run.web import serve

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / ".run").mkdir()
            directory = root / "data"
            directory.mkdir()
            for name, fields in SCHEMAS.items():
                with (directory / (name + ".csv")).open(
                    "w", encoding="utf-8", newline=""
                ) as stream:
                    if name == "sessions":
                        fields = fields[:-1]
                    writer = csv.DictWriter(stream, fieldnames=fields)
                    writer.writeheader()
                    if name == "sessions":
                        for sid, duration, temperature in [
                            ("first", 20, 0),
                            ("second", 60, None),
                        ]:
                            writer.writerow(
                                dict(
                                    session_id=sid,
                                    status="ok",
                                    date="2026-01-01",
                                    category="easy/easy_run",
                                    measured_s=duration,
                                    timer_s=duration,
                                    distance_m=100,
                                    temperature_c=temperature,
                                )
                            )
            hashes = {
                name: sha256((directory / (name + ".csv")).read_bytes()).hexdigest()
                for name in SCHEMAS
            }
            manifest = dict(
                hashes=hashes,
                progress_fingerprint=SETTINGS.fingerprint(),
                progress_settings=asdict(SETTINGS),
                hr_scores={"first": 42},
                hr_progress_scores={"first": 51},
            )
            manifest["generation"] = dataset_generation(manifest)
            (directory / "manifest.json").write_text(
                json.dumps(manifest), encoding="utf-8"
            )
            for sid in ("first", "second"):
                folder = root / "uncategorized" / sid
                folder.mkdir(parents=True)
                (folder / "run.fit").write_bytes(b"fit")

            initial = Analytics(directory).progress()
            cache = root / ".run/progress-cache.json"
            cached = cache.read_bytes()
            with (
                patch("run.web.ThreadingHTTPServer") as server,
                patch("garmin_fit_sdk.Decoder") as decoder,
                patch(
                    "run.weather.session_location",
                    side_effect=[
                        (48, 2, [(0, 20)]),
                        (48, 3, [(0, 60)]),
                        (48, 3, [(0, 60)]),
                    ],
                ),
                patch(
                    "run.weather.WeatherClient._fetch",
                    side_effect=[
                        dict(hourly=dict(time=[0, 3600], relative_humidity_2m=[0, 0])),
                        dict(hourly=dict(time=[0, 3600], temperature_2m=[24, 24])),
                        dict(
                            hourly=dict(
                                time=[0, 3600], relative_humidity_2m=[80.25, 80.25]
                            )
                        ),
                    ],
                ) as fetch,
                patch("run.weather.REQUEST_SPACING_S", 0),
                patch("run.sync_jobs.process") as process,
                patch("run.sync_jobs.synchronize") as synchronize,
            ):
                decoder.return_value.read.return_value = ({}, [])
                serve(root, 8765)
                handler = object.__new__(server.call_args.args[1])
                handler.headers = {"Host": "127.0.0.1:8765"}
                handler.send = Mock()

                def get(path):
                    handler.path = path
                    handler.do_GET()
                    payload, *status = handler.send.call_args.args
                    self.assertFalse(status, payload)
                    return payload

                # Prime the server's pace summary before the metadata updates.
                get("/api/dashboard")
                with patch("run.analysis.fit_day") as fit:
                    jobs = SyncJobs(root)
                    result = jobs.execute("sync-weather")
                    self.assertEqual(result["weather_result"]["updated"], 2)
                    self.assertEqual(result["weather_result"]["missing"], ["second"])
                    progress = get("/api/progress")
                    self.assertEqual(progress["cardiac"], initial["cardiac"])
                    self.assertEqual(
                        progress["temperatures"][0]["relative_humidity_pct"], 0
                    )
                    result = jobs.execute("sync-weather")
                    self.assertEqual(result["weather_result"]["enriched"], 2)
                    self.assertEqual(result["weather_result"]["requested"], 1)
                    self.assertEqual(
                        jobs.execute("sync-weather")["weather_result"]["requested"], 0
                    )

                    runs = get("/api/dashboard")["sessions"]
                    self.assertEqual([s["temperature_c"] for s in runs], [0, 24])
                    self.assertEqual(
                        [s["relative_humidity_pct"] for s in runs], [0, 80.25]
                    )
                    detail = get("/api/session/first")["session"]
                    self.assertEqual(detail["relative_humidity_pct"], 0)
                    self.assertEqual(
                        (detail["hr_score"], detail["hr_progress_score"]), (42, 51)
                    )
                    progress = get("/api/progress")
                    weather = progress["temperatures"][0]
                    self.assertEqual(weather["temperature_c"], 18)
                    self.assertEqual(weather["relative_humidity_pct"], 60.1875)
                    self.assertEqual(progress["cardiac"], initial["cardiac"])
                    fit.assert_not_called()

                self.assertEqual(fetch.call_count, 3)
                self.assertEqual(cache.read_bytes(), cached)
                process.assert_not_called()
                synchronize.assert_not_called()

    def test_active_midpoint_and_nearest_valid_gps(self):
        origin = datetime(2026, 1, 1, tzinfo=timezone.utc)
        samples = [
            type("Sample", (), dict(start=a, end=b)) for a, b in [(0, 10), (110, 140)]
        ]
        records = [
            dict(
                timestamp=origin + timedelta(seconds=t),
                position_lat=lat,
                position_long=0,
            )
            for t, lat in [(5, 0), (119, 2**29), (120, None), (135, 2**28)]
        ]
        with patch("run.fitio.measurements", return_value=(samples, {})):
            lat, lon, spans = session_location(
                dict(session_mesgs=[dict(start_time=origin)], record_mesgs=records)
            )
        self.assertEqual(lat, 45)
        self.assertEqual(lon, 0)
        self.assertEqual(sum(b - a for a, b in spans), 40)

    def test_no_gps_or_active_measurements(self):
        with patch("run.fitio.measurements", return_value=([], {})):
            self.assertIsNone(session_location({}))
        sample = type("Sample", (), dict(start=0, end=20))
        with patch("run.fitio.measurements", return_value=([sample], {})):
            self.assertIsNone(
                session_location(
                    dict(session_mesgs=[dict(start_time=datetime.now(timezone.utc))])
                )
            )

    def test_linear_integral_ignores_pauses_and_crosses_midnight(self):
        start = datetime(2026, 3, 28, 23, tzinfo=timezone.utc).timestamp()
        hourly = dict(
            time=[start + i * 3600 for i in range(4)], temperature_2m=[10, 20, 30, 40]
        )
        # Two active half-hours, separated by a pause; UTC also avoids DST ambiguity.
        spans = [(start + 1800, start + 3600), (start + 7200, start + 9000)]
        self.assertAlmostEqual(mean_weather(hourly, spans, "temperature_c"), 25)
        self.assertIsNone(
            mean_weather(hourly, [(start - 1, start + 10)], "temperature_c")
        )
        hourly["temperature_2m"][1] = None
        self.assertIsNone(mean_weather(hourly, spans, "temperature_c"))

    def test_missing_hour_is_not_interpolated(self):
        self.assertIsNone(
            mean_weather(
                dict(time=[0, 7200], temperature_2m=[10, 20]),
                [(0, 20)],
                "temperature_c",
            )
        )
        self.assertIsNone(
            mean_weather(dict(time=[], temperature_2m=[]), [(0, 20)], "temperature_c")
        )

    def test_temperature_only_cache_and_partial_response_are_reused(self):
        from hashlib import sha256

        with tempfile.TemporaryDirectory() as tmp:
            spans = [(0, 1800)]
            request = dict(
                latitude=48,
                longitude=2,
                start_date="1970-01-01",
                end_date="1970-01-01",
                hourly="temperature_2m",
                models="era5_land",
                timezone="GMT",
                timeformat="unixtime",
            )
            key = sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
            path = Path(tmp) / (key + ".json")
            path.write_text(
                json.dumps(
                    dict(
                        request=request,
                        response=dict(
                            hourly=dict(
                                time=[0, 3600],
                                temperature_2m=[10, 20],
                            )
                        ),
                    )
                ),
                encoding="utf-8",
            )
            fetch = Mock(side_effect=URLError("offline"))
            client = WeatherClient(tmp, fetch=fetch, sleep=lambda _: None)
            self.assertEqual(client.observations(48, 2, spans), {"temperature_c": 12.5})
            self.assertEqual(fetch.call_count, 3)
            fetch.reset_mock(side_effect=True)
            fetch.return_value = dict(
                hourly=dict(time=[0, 3600], relative_humidity_2m=[60, 64])
            )
            expected = {"temperature_c": 12.5, "relative_humidity_pct": 61}
            self.assertEqual(client.observations(48, 2, spans), expected)
            query = parse_qs(urlsplit(fetch.call_args.args[0]).query)
            self.assertEqual(query["hourly"], ["temperature_2m,relative_humidity_2m"])
            self.assertEqual(client.observations(48, 2, spans), expected)
            fetch.assert_called_once()

    def test_humidity_rejects_invalid_samples_and_keeps_valid_zero(self):
        for invalid in (float("inf"), float("nan"), -1, 101, None):
            hourly = dict(time=[0, 3600], relative_humidity_2m=[0, invalid])
            self.assertIsNone(mean_weather(hourly, [(0, 60)], "relative_humidity_pct"))
        hourly = dict(time=[0, 3600], relative_humidity_2m=[0, 0])
        self.assertEqual(mean_weather(hourly, [(0, 60)], "relative_humidity_pct"), 0)

    def test_daily_duration_weighting_and_partial_coverage(self):
        rows = [
            dict(
                status="ok", date="2026-01-01", measured_s=duration, temperature_c=temp
            )
            for duration, temp in [(20, 10), (60, 30), (40, None)]
        ]
        daily = daily_weather(rows)[0]
        self.assertEqual(daily["temperature_c"], 25)
        self.assertEqual(daily["weather_sessions"], 2)
        self.assertEqual(daily["total_sessions"], 3)
        self.assertIsNone(daily_weather([rows[-1]])[0]["temperature_c"])
        self.assertEqual(daily_weather([]), [])

    def test_weather_does_not_change_either_regression(self):
        from run.progress_model import fit_day, summarize
        from run.tables import load_table
        from run.progress_model import nonoverlapping
        from datetime import date

        directory = Path("data")
        if not directory.exists():
            self.skipTest("Local history unavailable")
        from run.tables import iter_table

        sessions = load_table(directory, "sessions")
        if not sessions:
            self.skipTest("Local history unavailable")
        windows = nonoverlapping(iter_table(directory, "hr_windows"), presorted=True)
        day = date.fromisoformat(max(s["date"] for s in sessions))
        before = summarize(fit_day(windows, day, sessions=sessions))
        changed = [
            dict(s, temperature_c=40, relative_humidity_pct=61) for s in sessions
        ]
        after = summarize(fit_day(windows, day, sessions=changed))
        self.assertEqual(before, after)
