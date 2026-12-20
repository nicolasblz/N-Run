from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from run.events import (
    Event,
    load_events,
    resolve_events,
    event_effort,
    nearby_warmups,
)
from run.session_labels import canonical_label


def description(identity, distance=10000, efforts=()):
    return dict(
        identity=identity,
        distance_m=distance,
        timer_seconds=2400,
        elapsed_seconds=2400,
        pattern=dict(efforts=list(efforts)),
    )


class EventTests(unittest.TestCase):
    def test_display_names_follow_csv_rename_without_reclassifying(self):
        import json
        from run.events import event_names

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "user").mkdir()
            (root / "categorized").mkdir()
            event = Event("2026-01-01", "race", 10, "Old name")
            match = dict(
                event=event.__dict__, status="matched", key=event.key, activity_id="123"
            )
            (root / "categorized/manifest.json").write_text(
                json.dumps(
                    dict(activities=[dict(source="session/run.fit", event=match)])
                )
            )
            csv = root / "user/events.csv"
            csv.write_text("date,type,distance_km,name\n2026-01-01,race,10,New name\n")
            self.assertEqual(event_names(root), {"session": "New name"})
            csv.write_text("date,type,distance_km,name\n2026-01-02,race,10,New name\n")
            self.assertEqual(event_names(root), {})

    def test_warmups_require_timing_intensity_and_location(self):
        from datetime import date
        from dataclasses import replace
        from run.classification import Session

        main = Session("race", date(2026, 1, 1), "", "", 40, 10, (), False)
        warm = replace(main, identity="warm", minutes=15, km=2, title="warm up")
        matches = {"race": dict(effort=dict(seconds=2400, distance=10000))}
        context = {
            "race": dict(date="2026-01-01 10:00:00"),
            "warm": dict(date="2026-01-01 09:30:00"),
        }
        self.assertEqual(
            nearby_warmups(
                [main, warm], matches, context, Path("."), lambda *a: (0.8, 0.05)
            ),
            {"warm": "race"},
        )
        context["warm"]["date"] = "2026-01-01 10:30:00"
        self.assertEqual(
            nearby_warmups(
                [main, warm], matches, context, Path("."), lambda *a: (0.8, 0.05)
            ),
            {},
        )
        context["warm"]["date"] = "2026-01-01 09:30:00"
        self.assertEqual(
            nearby_warmups(
                [main, replace(warm, title="")],
                matches,
                context,
                Path("."),
                lambda *a: None,
            ),
            {},
        )
        self.assertEqual(
            nearby_warmups(
                [main, warm],
                matches,
                context,
                Path("."),
                lambda key, last: (0.8, 0.05) if key == "race" else (0.9, 0.05),
            ),
            {},
        )

    def test_optional_file_validation_and_duplicates(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(load_events(root), [])
            (root / "user").mkdir()
            path = root / "user/events.csv"
            header = "date,type,distance_km,name\n"
            for row in (
                "2026-02-30,race,10,Race\n",
                "2026-02-01,other,10,Race\n",
                "2026-02-01,test,nan,Test\n",
                "2026-02-01,race,10,Race\n" * 2,
            ):
                path.write_text(header + row)
                with self.assertRaises(ValueError):
                    load_events(root)

    def test_race_matching_rejects_warmup_and_wrong_day(self):
        event = Event("2026-05-14", "race", 10, "Race")
        descriptions = {
            key: description(key, d)
            for key, d in [("main", 10066), ("warm", 1800), ("other-day", 10000)]
        }
        context = {
            key: dict(date=day, activity_id=i)
            for i, (key, day) in enumerate(
                [
                    ("main", "2026-05-14 10:00:00"),
                    ("warm", "2026-05-14 09:00:00"),
                    ("other-day", "2026-05-15 10:00:00"),
                ]
            )
        }
        result = resolve_events([event], descriptions, context, lambda *a: None)
        self.assertEqual(result[0]["identity"], "main")

    def test_ties_remain_ambiguous_and_ids_resolve_them(self):
        event = Event("2026-01-01", "race", 10, "Race")
        descriptions = {key: description(key) for key in ("a", "b")}
        context = {
            key: dict(date=event.date, activity_id=i)
            for i, key in enumerate(("a", "b"), 1)
        }
        self.assertEqual(
            resolve_events([event], descriptions, context, lambda *a: None)[0][
                "status"
            ],
            "ambiguous",
        )
        result = resolve_events(
            [event],
            descriptions,
            context,
            lambda *a: None,
            {event.key: dict(activity_id="2")},
        )
        self.assertEqual(result[0]["identity"], "b")
        explicit = Event(event.date, "race", 10, "Race", "1")
        self.assertEqual(
            resolve_events([explicit], descriptions, context, lambda *a: None)[0][
                "identity"
            ],
            "a",
        )
        # Stale bindings do not authorize a mismatch.
        descriptions["b"]["distance_m"] = 2000
        self.assertEqual(
            resolve_events(
                [event],
                descriptions,
                context,
                lambda *a: None,
                {event.key: dict(activity_id="2")},
            )[0]["identity"],
            "a",
        )

    def test_embedded_test_uses_measured_work_and_not_session_totals(self):
        event = Event("2026-01-01", "test", 5, "Test")
        d = description(
            "a", 10000, [dict(distance=5000, seconds=1200, start=1000, end=2200)]
        )
        effort = event_effort(
            d, event, lambda *a: self.fail("Recorded work should be sufficient")
        )
        self.assertEqual(
            canonical_label(
                dict(structure_label="Run"), "performance/test", 10000, 4000, effort
            ),
            "5.00 km @ 4:00/km | 20:00",
        )
        d["pattern"]["efforts"] *= 2
        self.assertIsNone(event_effort(d, event, lambda *a: None))

    def test_continuous_segment_fallback_and_competing_events(self):
        event = Event("2026-01-01", "test", 0.4, "Test")
        d = description("a", 5000)
        best = dict(distance_m=400, duration_s=60, start_s=1800, end_s=1860)
        effort = event_effort(d, event, lambda identity, target: best)
        self.assertEqual(effort["source"], "continuous_segment")
        events = [
            Event(event.date, "race", 5, "Race"),
            Event(event.date, "test", 5, "Test"),
        ]
        result = resolve_events(
            events,
            {"a": d},
            {"a": dict(date=event.date, activity_id=1)},
            lambda *a: best,
        )
        self.assertTrue(all(r["status"] == "conflict" for r in result))


if __name__ == "__main__":
    unittest.main()
