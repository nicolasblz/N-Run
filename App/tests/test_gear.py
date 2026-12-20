import csv
import io
import json
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4
from unittest.mock import Mock, patch

from run.gear import GearConflict, apply_references, mutate, read


class GearTests(unittest.TestCase):
    def test_recorded_lap_overrides_split_mileage_until_whole_run_assignment(self):
        self.change(action="save", shoe=self.a)
        self.change(action="save", shoe=self.b)
        payload = dict(
            action="assign_laps",
            activity_id="123",
            default_shoe_id=self.a["id"],
            laps={"1": self.b["id"], "2": None},
        )
        with patch(
            "run.session_detail.lap_distances", return_value={"1": 2000, "2": 1000}
        ):
            result = self.change(**payload)
            with self.assertRaisesRegex(ValueError, "recorded lap"):
                self.change(**dict(payload, laps={"99": self.b["id"]}))
        shoes = {s["id"]: s for s in result["shoes"]}
        self.assertAlmostEqual(shoes[self.a["id"]]["logged_km"], 2.012345)
        self.assertAlmostEqual(shoes[self.b["id"]]["logged_km"], 2)
        unchanged = self.change(action="assign", changes={"456": self.b["id"]})
        self.assertEqual(unchanged["lap_assignments"], result["lap_assignments"])
        restored = self.change(action="assign", changes={"123": self.a["id"]})
        self.assertEqual(restored["lap_assignments"], {})
        shoes = {s["id"]: s for s in restored["shoes"]}
        self.assertAlmostEqual(shoes[self.a["id"]]["logged_km"], 5.012345)
        self.assertAlmostEqual(shoes[self.b["id"]]["logged_km"], 8.000123)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / ".run").mkdir()
        (self.root / "data").mkdir()
        self.registry = {
            "activities": {"123": {"file": "a/run.fit"}, "456": {"file": "b/run.fit"}}
        }
        self.publish()
        self.a = dict(
            id=str(uuid4()),
            brand="Asics",
            model="Model",
            initial_km=100.25,
            limit_km=1000,
        )
        self.b = dict(self.a, id=str(uuid4()))

    def publish(self):
        (self.root / ".run/garmin-sync.json").write_text(json.dumps(self.registry))
        with (self.root / "data/sessions.csv").open("w", newline="") as f:
            w = csv.DictWriter(
                f, fieldnames=["session_id", "distance_m", "description"]
            )
            w.writeheader()
            w.writerows(
                [
                    dict(session_id="a", distance_m=5012.345, description="changed"),
                    dict(session_id="b", distance_m=8000.123, description="easy"),
                ]
            )

    def change(self, **payload):
        return mutate(self.root, dict(revision=read(self.root)["revision"], **payload))

    def test_transfer_precise_totals_delete_and_persistence(self):
        self.change(action="save", shoe=self.a)
        self.change(action="save", shoe=self.b)
        self.change(action="assign", changes={"123": self.a["id"], "456": self.a["id"]})
        result = self.change(action="assign", changes={"123": self.b["id"]})
        by_id = {s["id"]: s for s in result["shoes"]}
        self.assertAlmostEqual(by_id[self.a["id"]]["logged_km"], 8.000123)
        self.assertAlmostEqual(by_id[self.b["id"]]["logged_km"], 5.012345)
        before = (self.root / "user/gear.json").read_bytes()
        self.registry["activities"]["789"] = {"file": "new/run.fit"}
        self.publish()  # Simulated sync and rebuilt analytical table.
        self.assertEqual(read(self.root)["assignments"], result["assignments"])
        self.assertEqual((self.root / "user/gear.json").read_bytes(), before)
        self.assertEqual(read(self.root)["assignments"]["123"], self.b["id"])
        self.change(action="delete", id=self.b["id"], confirmed=True)
        self.assertNotIn("123", read(self.root)["assignments"])
        self.assertTrue((self.root / "data/sessions.csv").exists())

    def test_mileage_limit_defaults_persists_and_rejects_invalid_values(self):
        legacy = {k: v for k, v in self.a.items() if k != "limit_km"}
        self.change(action="save", shoe=legacy)
        self.assertEqual(read(self.root)["shoes"][0]["limit_km"], 1000)
        self.change(action="save", shoe=dict(self.a, limit_km=750))
        self.change(action="save", shoe=legacy)
        self.assertEqual(read(self.root)["shoes"][0]["limit_km"], 750)
        before = (self.root / "user/gear.json").read_bytes()
        for limit in (0, -1, float("nan"), float("inf"), True, "1000", None):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                self.change(action="save", shoe=dict(self.a, limit_km=limit))
            self.assertEqual((self.root / "user/gear.json").read_bytes(), before)

    def test_conflicts_invalid_requests_do_not_write(self):
        self.change(action="save", shoe=self.a)
        revision = read(self.root)["revision"]
        self.change(action="assign", changes={"123": self.a["id"]})
        before = (self.root / "user/gear.json").read_bytes()
        with self.assertRaises(GearConflict):
            mutate(
                self.root,
                dict(action="assign", changes={"456": None}, revision=revision),
            )
        for payload in (
            dict(action="assign", changes={"123": None, "999": self.a["id"]}),
            dict(action="delete", id=self.a["id"]),
            dict(action="save", shoe=dict(self.a, initial_km=float("nan"))),
        ):
            with self.assertRaises(ValueError):
                self.change(**payload)
            self.assertEqual((self.root / "user/gear.json").read_bytes(), before)

    def test_corrupt_storage_is_preserved(self):
        (self.root / "user").mkdir()
        path = self.root / "user/gear.json"
        path.write_text("broken")
        with self.assertRaises(ValueError):
            self.change(action="save", shoe=self.a)
        self.assertEqual(path.read_text(), "broken")

    def test_legacy_shoes_keep_identity_mileage_and_assignments(self):
        (self.root / "user").mkdir()
        path = self.root / "user/gear.json"
        path.write_text(
            json.dumps(
                dict(
                    version=1,
                    shoes=[
                        dict(
                            {k: v for k, v in self.a.items() if k != "limit_km"},
                            name="Old name",
                            archived=True,
                        )
                    ],
                    assignments={"123": self.a["id"]},
                )
            )
        )
        result = read(self.root)
        self.assertEqual(result["version"], 2)
        self.assertEqual(result["shoes"][0]["limit_km"], 1000)
        self.assertNotIn("name", result["shoes"][0])
        self.assertNotIn("archived", result["shoes"][0])
        self.assertEqual(result["shoes"][0]["id"], self.a["id"])
        self.assertAlmostEqual(result["shoes"][0]["logged_km"], 5.012345)
        self.change(action="save", shoe=self.a)
        persisted = json.loads(path.read_text())
        self.assertEqual(persisted["shoes"], [self.a])
        self.assertEqual(persisted["assignments"], {"123": self.a["id"]})

    def append_run(self, aid, sid, category, status="ok"):
        self.registry["activities"][aid] = {"file": f"{sid}/run.fit"}
        (self.root / ".run/garmin-sync.json").write_text(json.dumps(self.registry))
        path = self.root / "data/sessions.csv"
        with path.open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        rows.append(
            dict(
                session_id=sid,
                distance_m=1000,
                description="new",
                category=category,
                status=status,
            )
        )
        with path.open("w", newline="") as stream:
            writer = csv.DictWriter(
                stream,
                fieldnames=[
                    "session_id",
                    "distance_m",
                    "description",
                    "category",
                    "status",
                ],
            )
            writer.writeheader()
            for row in rows:
                writer.writerow({"category": "easy/easy_run", "status": "ok", **row})

    def test_reference_shoes_apply_only_to_new_subtypes_once_and_preserve_manual_choices(
        self,
    ):
        self.change(action="save", shoe=self.a)
        self.change(action="save", shoe=self.b)
        self.change(
            action="references",
            references={"easy/easy_run": self.a["id"], "long/steady": self.b["id"]},
        )
        self.assertEqual(apply_references(self.root), 0)
        self.assertEqual(read(self.root)["assignments"], {})
        self.append_run("789", "c", "easy/easy_run")
        self.append_run("790", "d", "long/steady")
        self.append_run("791", "e", "easy/base")
        self.append_run("792", "f", "easy/easy_run")
        self.change(action="assign", changes={"792": self.b["id"]})
        self.assertEqual(apply_references(self.root), 2)
        self.assertEqual(
            read(self.root)["assignments"],
            {"789": self.a["id"], "790": self.b["id"], "792": self.b["id"]},
        )
        self.change(action="assign", changes={"789": None})
        self.assertEqual(apply_references(self.root), 0)
        self.change(action="references", references={"easy/easy_run": self.b["id"]})
        self.assertEqual(apply_references(self.root), 0)
        self.assertNotIn("789", read(self.root)["assignments"])
        self.append_run("793", "g", "easy/easy_run")
        self.assertEqual(apply_references(self.root), 1)
        self.assertEqual(read(self.root)["assignments"]["793"], self.b["id"])
        self.append_run("794", "h", "easy/easy_run")
        self.change(action="assign", changes={"794": None})
        self.assertEqual(apply_references(self.root), 0)
        self.assertNotIn("794", read(self.root)["assignments"])

    def test_delete_and_invalid_references(self):
        self.change(action="save", shoe=self.a)
        for references in ({"invalid": self.a["id"]}, {"speed": "missing"}):
            with self.assertRaises(ValueError):
                self.change(action="references", references=references)
        self.change(action="references", references={"speed": self.a["id"]})
        self.change(action="delete", id=self.a["id"], confirmed=True)
        self.assertEqual(read(self.root)["references"], {})

    def test_sync_applies_reference_after_processing_without_network(self):
        from run.sync_jobs import SyncJobs

        order = []
        with (
            patch(
                "run.sync_jobs.synchronize",
                side_effect=lambda *a, **kw: order.append("import"),
            ),
            patch(
                "run.sync_jobs.process",
                side_effect=lambda *a, **kw: order.append("process"),
            ),
            patch(
                "run.gear.apply_references",
                side_effect=lambda *a: order.append("gear"),
            ),
        ):
            SyncJobs(self.root)._run("sync-activities", {"id": "test"})
        self.assertEqual(order, ["import", "process", "gear"])

    def test_http_routes_and_origin_leave_analytical_tables_untouched(self):
        from run.web import serve

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            handlers = []
            with patch(
                "run.web.ThreadingHTTPServer",
                side_effect=lambda addr, handler: handlers.append(handler) or Mock(),
            ):
                serve(root)
            before = {p.name: p.read_bytes() for p in (root / "data").iterdir()}
            handler = object.__new__(handlers[0])
            handler.path = "/api/gear"
            handler.headers = {
                "Host": "127.0.0.1:8765",
                "Origin": "http://evil.example",
            }
            handler.send = Mock()
            handler.do_POST()
            self.assertEqual(handler.send.call_args.args[1], 403)
            body = json.dumps(
                dict(action="save", shoe=self.a, revision=read(root)["revision"])
            ).encode()
            handler.headers.update(
                Origin="http://127.0.0.1:8765", **{"Content-Length": str(len(body))}
            )
            handler.rfile = io.BytesIO(body)
            handler.do_POST()
            self.assertEqual(
                handler.send.call_args.args[0]["shoes"][0]["id"], self.a["id"]
            )
            handler.do_GET()
            self.assertEqual(
                handler.send.call_args.args[0]["shoes"][0]["initial_km"], 100.25
            )
            self.assertEqual(
                before, {p.name: p.read_bytes() for p in (root / "data").iterdir()}
            )
