import csv
import io
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch, Mock
from uuid import uuid4

from run.planning import read, mutate, bounds, PlanningConflict


class PlanningTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def row(self, **kwargs):
        return dict(
            id=str(uuid4()),
            date=read(self.root)["today"],
            category="easy/easy_run",
            title='Easy, "relaxed" - été',
            **kwargs,
        )

    def save(self, row, action="save", revision=None):
        return mutate(
            self.root,
            dict(
                action=action,
                session=row,
                revision=revision or read(self.root)["revision"],
            ),
        )

    def test_missing_file_and_csv_round_trip_update_delete(self):
        self.assertEqual(read(self.root)["sessions"], [])
        self.assertFalse((self.root / "user").exists())
        row = self.row()
        self.save(row)
        self.assertEqual(read(self.root)["sessions"], [row])
        row["title"] = "Changed"
        self.save(row)
        self.assertEqual(read(self.root)["sessions"], [row])
        self.save(row, "delete")
        self.assertEqual(read(self.root)["sessions"], [])

    def test_clear_through_today_keeps_future_plans_and_checks_confirmation_date(self):
        with patch(
            "run.planning.bounds",
            return_value=(date(2026, 11, 18), date(2027, 5, 31)),
        ):
            past = self.row()
            self.save(past)
            today = dict(self.row(), date="2026-11-19")
            future = dict(self.row(), date="2026-11-20")
            self.save(today)
            self.save(future)
            payload = dict(
                action="delete_through_today",
                through_date="2026-11-19",
                revision=read(self.root)["revision"],
            )
            with self.assertRaises(PlanningConflict):
                mutate(self.root, payload)
        with patch(
            "run.planning.bounds",
            return_value=(date(2026, 11, 19), date(2027, 5, 31)),
        ):
            with self.assertRaises(PlanningConflict):
                mutate(self.root, dict(payload, revision="stale"))
            self.assertEqual(mutate(self.root, payload)["sessions"], [future])
            self.assertEqual(read(self.root)["sessions"], [future])

    def test_clear_all_removes_only_plans_and_rejects_stale_revisions(self):
        with patch(
            "run.planning.bounds",
            return_value=(date(2026, 11, 18), date(2027, 5, 31)),
        ):
            for day in ("2026-11-18", "2026-11-19", "2026-11-20"):
                self.save(dict(self.row(), date=day))
        data = self.root / "data"
        data.mkdir()
        activity = data / "sessions.csv"
        activity.write_bytes(b"recorded activity must remain intact")
        with patch(
            "run.planning.bounds",
            return_value=(date(2026, 11, 19), date(2027, 5, 31)),
        ):
            payload = dict(action="delete_all", revision=read(self.root)["revision"])
            with self.assertRaises(PlanningConflict):
                mutate(self.root, dict(payload, revision="stale"))
            self.assertEqual(len(read(self.root)["sessions"]), 3)
            result = mutate(self.root, payload)
            self.assertEqual(result["sessions"], [])
            self.assertEqual(read(self.root)["sessions"], [])
            self.assertEqual(
                mutate(self.root, dict(payload, revision=result["revision"])), result
            )
            self.assertEqual(
                activity.read_bytes(), b"recorded activity must remain intact"
            )

    def test_conflict_idempotency_multiple_and_corrupt_file_preserved(self):
        revision = read(self.root)["revision"]
        a, b = self.row(), self.row()
        self.save(a)
        self.assertEqual(self.save(a, revision=revision)["sessions"], [a])
        with self.assertRaises(PlanningConflict):
            self.save(b, revision=revision)
        self.save(b)
        self.assertEqual(len(read(self.root)["sessions"]), 2)
        path = self.root / "user/planned_sessions.csv"
        path.write_text("bad,csv\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.save(a)
        self.assertEqual(path.read_text(), "bad,csv\n")

    def test_validation_dates_readonly_and_horizon(self):
        for change in (
            dict(title="  "),
            dict(category="easy/unknown"),
            dict(date="2020-01-01"),
            dict(date="2099-01-01"),
        ):
            row = self.row()
            row.update(change)
            with self.assertRaises(ValueError):
                self.save(row)
        row = self.row()
        row["date"] = read(self.root)["last_date"]
        self.save(row)
        with patch(
            "run.planning.bounds",
            return_value=(date(2100, 1, 1), date(2100, 7, 31)),
        ):
            with self.assertRaises(ValueError):
                self.save(row, "delete")

    def test_bounds_month_lengths_and_timezone(self):
        for today, expected in (
            (date(2023, 8, 31), date(2024, 2, 29)),
            (date(2024, 8, 1), date(2025, 2, 28)),
            (date(2026, 11, 14), date(2027, 5, 31)),
        ):
            with patch("run.planning.datetime") as clock:
                clock.now.return_value.date.return_value = today
                self.assertEqual(bounds(self.root), (today, expected))

    def test_http_routes_origin_and_independence_from_analytics(self):
        from run.web import serve

        captured = []
        with patch(
            "run.web.ThreadingHTTPServer",
            side_effect=lambda addr, handler: (captured.append(handler) or Mock()),
        ):
            serve(self.root, 8765)
        handler = object.__new__(captured[0])
        handler.headers = {"Host": "127.0.0.1:8765", "Origin": "http://evil.example"}
        handler.path = "/api/planning"
        handler.send = Mock()
        handler.do_POST()
        self.assertEqual(handler.send.call_args.args[1], 403)
        payload = json.dumps(
            dict(
                action="save", session=self.row(), revision=read(self.root)["revision"]
            )
        ).encode()
        handler.headers.update(
            Origin="http://127.0.0.1:8765", **{"Content-Length": str(len(payload))}
        )
        handler.rfile = io.BytesIO(payload)
        handler.do_POST()
        self.assertEqual(len(handler.send.call_args.args[0]["sessions"]), 1)
        handler.do_GET()
        self.assertEqual(len(handler.send.call_args.args[0]["sessions"]), 1)
        with (self.root / "data/sessions.csv").open() as stream:
            self.assertEqual(list(csv.DictReader(stream)), [])
