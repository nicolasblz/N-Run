"""Exercise the Garmin pipeline without credentials, network or personal fixtures."""

import io
import json
import tempfile
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from garmin_fit_sdk import Encoder

from run.checksums import file_sha256
from run.garmin_sync import synchronize
from run.sync_jobs import process
from run.tables import load_table


def indoor_run():
    """A synthetic 1 km treadmill run without GPS, heart rate or lap messages."""
    start = datetime(2024, 2, 29, 20, tzinfo=timezone.utc)
    fit = Encoder()
    fit.on_mesg(0, {"type": "activity", "time_created": start})
    for second in range(0, 501, 2):
        fit.on_mesg(20, {"timestamp": start + timedelta(seconds=second), "distance": second * 2})
    fit.on_mesg(18, {
        "sport": "running",
        "sub_sport": "treadmill",
        "start_time": start,
        "timestamp": start + timedelta(seconds=500),
        "total_timer_time": 500,
        "total_elapsed_time": 500,
        "total_distance": 1000,
    })
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("indoor.fit", fit.close())
    return output.getvalue()


class NewRunnerTests(unittest.TestCase):
    def test_first_import_local_date_and_repeat_sync(self):
        client = Mock()
        types = [{"typeKey": "running"}, {"typeKey": "indoor", "parentTypeKey": "running"}]
        activities = [{
            "activityId": 42,
            "activityType": {"typeKey": "indoor"},
            "startTimeLocal": "2024-03-01 05:00:00",
        }]
        client.get.side_effect = [types, activities, [], types, activities, []]
        client.request.return_value = indoor_run()
        with tempfile.TemporaryDirectory() as tmp, patch("run.garmin_sync.time.sleep"):
            root = Path(tmp)
            user = root / "user"
            user.mkdir()
            (user / "config.json").write_text(json.dumps({"timezone": "Asia/Tokyo"}))
            self.assertEqual(synchronize(root, client=client)["downloaded"], 1)
            process(root)
            session, = load_table(root / "data", "sessions")
            self.assertEqual(session["date"], "2024-03-01")
            self.assertEqual(session["status"], "ok")
            self.assertAlmostEqual(session["distance_m"], 1000)
            with patch("run.checksums.file_sha256", wraps=file_sha256) as checksum:
                self.assertEqual(synchronize(root, client=client)["existing"], 1)
                checksum.assert_called_once()
            client.request.assert_called_once()
