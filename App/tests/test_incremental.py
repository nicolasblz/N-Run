import json
import tempfile
import unittest
from datetime import date
from hashlib import sha256
from pathlib import Path
from threading import Lock
from unittest.mock import patch

from run.analysis import Analytics
from run.export_data import export
from run.tables import Track, SCHEMAS
from test_tables import points


class IncrementalTests(unittest.TestCase):
    def test_performance_cache_matches_full_calculation_and_refreshes_changed_sessions(
        self,
    ):
        import csv
        from run.effort_selection import select_efforts

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "data"
            directory.mkdir()
            (directory / "manifest.json").write_text(
                json.dumps(dict(session_fingerprints={"a": "a", "b": "b"}))
            )
            with (directory / "samples.csv").open("w", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=SCHEMAS["samples"])
                writer.writeheader()
                for sid in ("a", "b"):
                    for row in points(seconds=420):
                        writer.writerow(dict(row, session_id=sid))
            sessions = [
                dict(
                    session_id=sid,
                    status="ok",
                    date="2026-01-01",
                    category="performance/race",
                    description="Race",
                )
                for sid in ("a", "b")
            ]
            intervals = [
                dict(session_id=sid, role="steady", chain_id=0, start_s=0, end_s=420)
                for sid in ("a", "b")
            ]
            first = select_efforts(directory, sessions, intervals)
            with patch.object(
                Track,
                "best",
                side_effect=AssertionError("Unchanged efforts must be reused"),
            ):
                original_open = Path.open
                def cached_open(path, *args, **kwargs):
                    if path.name == "samples.csv":
                        raise AssertionError("Cached records must not scan samples")
                    return original_open(path, *args, **kwargs)
                with patch.object(Path, "open", cached_open):
                    self.assertEqual(select_efforts(directory, sessions, intervals), first)
            sessions[1]["description"] = "Updated"
            original = Track.best
            calls = []

            def best(track, *args):
                calls.append(track.points[0]["session_id"])
                return original(track, *args)

            with patch.object(Track, "best", best):
                incremental = select_efforts(directory, sessions, intervals)
            self.assertEqual(set(calls), {"b"})
            self.assertEqual(
                incremental,
                select_efforts(directory, sessions, intervals, use_cache=False),
            )

    def test_export_reuses_unchanged_sessions_and_matches_full_rebuild(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            descriptions = {}
            categories = {}

            def add(sid):
                path = root / "uncategorized" / sid / "run.fit"
                path.parent.mkdir(parents=True)
                path.write_bytes(sid.encode())
                identity = f"{sid}/run.fit"
                descriptions[sid] = dict(
                    identity=identity,
                    sha256=sha256(path.read_bytes()).hexdigest(),
                    status="ok",
                    structure_label="7 min",
                    pattern={},
                )
                categories[sid] = dict(
                    source=identity, category="easy/easy_run", title="Run"
                )

            def save():
                for folder, rows in [
                    ("descriptions", descriptions),
                    ("categorized", categories),
                ]:
                    (root / folder).mkdir(exist_ok=True)
                    (root / folder / "manifest.json").write_text(
                        json.dumps(dict(activities=list(rows.values())))
                    )

            def samples(messages, sid):
                rows = points(seconds=60 if sid == "a" else 420)
                for row in rows:
                    row.update(session_id=sid, timer_active=1)
                return rows, [Track(rows)], {}

            def session(sid, tracks, metadata, description, *args):
                return dict(
                    session_id=sid,
                    status="ok",
                    date="2026-01-01",
                    description=description["structure_label"],
                    category="easy/easy_run",
                    timer_s=tracks[0].times[-1],
                )

            with (
                patch("run.export_data.Decoder") as decoder,
                patch("run.export_data.sample_rows", side_effect=samples),
                patch("run.export_data.session_row", side_effect=session),
                patch("run.export_data.interval_rows", return_value=[]),
            ):
                # Conservation still applies; provide the actual measured partition.
                from run.export_data import interval_rows

                interval_rows.side_effect = lambda sid, tracks, *args, **kwargs: [
                    dict(
                        interval_id=sid,
                        session_id=sid,
                        duration_s=tracks[0].times[-1],
                        distance_m=tracks[0].distance[-1],
                        role="steady",
                    )
                ]
                decoder.return_value.read.return_value = ({}, [])
                add("a")
                add("c")
                save()
                self.assertEqual(export(root)["errors"], [])
                add("b")
                save()
                decoder.reset_mock()
                updates = []
                incremental = export(root, notify=lambda **kw: updates.append(kw))
                self.assertEqual(decoder.call_count, 1)
                exported = [
                    u["completed"]
                    for u in updates
                    if u["stage"] == "Building analytical tables"
                ]
                self.assertEqual(exported, [0, 1, 2, 3])
                self.assertEqual(
                    updates[-1],
                    dict(stage="Validating analytical tables", completed=5, total=5),
                )
                full = export(root, use_cache=False)
                self.assertEqual(incremental, full)
                # Changes, deletion, and a table with no rows for one session.
                descriptions["c"]["structure_label"] = "Changed"
                (root / "uncategorized/a/run.fit").unlink()
                del descriptions["a"]
                del categories["a"]
                save()
                decoder.reset_mock()
                incremental = export(root)
                self.assertEqual(decoder.call_count, 1)
                self.assertEqual(incremental, export(root, use_cache=False))
                # Corruption forces recomputation instead of copying invalid results.
                with (root / "data/samples.csv").open("a") as stream:
                    stream.write("broken\n")
                decoder.reset_mock()
                export(root)
                self.assertEqual(decoder.call_count, 2)

    def test_progress_reuses_only_identical_rolling_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "data"
            directory.mkdir()
            sessions = [
                dict(session_id="first", date="2026-01-01", status="ok"),
                dict(session_id="last", date="2026-03-01", status="ok"),
            ]

            def analytics(generation):
                (directory / "manifest.json").write_text(
                    json.dumps(dict(generation=generation))
                )
                a = Analytics.__new__(Analytics)
                a.directory = directory
                a.generation = generation
                a.sessions = list(sessions)
                a.windows = []
                a._progress_lock = Lock()
                return a

            analytics("first").progress()
            sessions.append(dict(session_id="new", date="2026-03-02", status="ok"))
            from run.analysis import fit_day

            with patch("run.analysis.fit_day", wraps=fit_day) as fit:
                incremental = analytics("second").progress()
                self.assertEqual(fit.call_count, 1)
            cache = directory.parent / ".run/progress-cache.json"
            cache.unlink()
            self.assertEqual(incremental, analytics("second").progress())
            sessions.append(
                dict(session_id="late-upload", date="2026-01-15", status="ok")
            )
            with patch("run.analysis.fit_day", wraps=fit_day) as fit:
                incremental = analytics("third").progress()
                self.assertEqual(fit.call_count, 30)
                self.assertEqual(fit.call_args_list[0].args[1], date(2026, 1, 15))
                self.assertEqual(fit.call_args_list[-1].args[1], date(2026, 2, 13))
            cache.unlink()
            self.assertEqual(incremental, analytics("third").progress())


if __name__ == "__main__":
    unittest.main()
