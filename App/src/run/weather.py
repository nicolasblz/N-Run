"""Explicit, cached historical weather enrichment; never used by regression fits."""


import csv
import json
import os
import shutil
import tempfile
import time
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

from .checksums import file_sha256
from .hr_score import dataset_generation
from .managed_files import atomic_json, remove_tree
from .tables import SCHEMA_VERSION, WEATHER_FIELDS, number

MODEL = "era5_land"
ENDPOINT = "https://archive-api.open-meteo.com/v1/archive"
TIMEOUT_S = 30
ATTEMPTS = 3
REQUEST_SPACING_S = 1.1
VARIABLES = dict(zip(WEATHER_FIELDS, ("temperature_2m", "relative_humidity_2m")))


def session_location(messages):
    from .fitio import measurements, chronological_records

    samples, _ = measurements(messages)
    if not samples:
        return None
    origin = messages["session_mesgs"][0]["start_time"].timestamp()
    spans = [(origin + s.start, origin + s.end) for s in samples]
    halfway = sum(b - a for a, b in spans) / 2
    for a, b in spans:
        if halfway <= b - a:
            midpoint = a + halfway
            break
        halfway -= b - a
    locations = []
    for r in chronological_records(messages.get("record_mesgs", [])):
        lat, lon = r.get("position_lat"), r.get("position_long")
        if not number(lat) or not number(lon):
            continue
        lat, lon = lat * 180 / 2**31, lon * 180 / 2**31
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            locations.append((abs(r["timestamp"].timestamp() - midpoint), lat, lon))
    if not locations:
        return None
    _, lat, lon = min(locations)
    return lat, lon, spans


def valid_weather_value(field, value):
    return number(value) and (field != "relative_humidity_pct" or 0 <= value <= 100)


def mean_weather(hourly, spans, field):
    times, values = hourly.get("time"), hourly.get(VARIABLES[field])
    if not isinstance(times, list) or not isinstance(values, list):
        return None
    if len(times) != len(values) or len(times) < 2:
        return None
    if any(not number(t) for t in times) or any(
        b <= a for a, b in zip(times, times[1:])
    ):
        return None
    area = duration = 0.0
    for start, end in spans:
        if not (times[0] <= start < end <= times[-1]):
            return None
        cursor = start
        while cursor < end:
            i = min(len(times) - 2, bisect_right(times, cursor) - 1)
            a, b = times[i : i + 2]
            lo, hi = values[i : i + 2]
            if b - a != 3600 or not all(
                valid_weather_value(field, v) for v in (lo, hi)
            ):
                return None
            stop = min(end, b)
            left = lo + (hi - lo) * (cursor - a) / (b - a)
            right = lo + (hi - lo) * (stop - a) / (b - a)
            area += (left + right) / 2 * (stop - cursor)
            duration += stop - cursor
            cursor = stop
    value = area / duration if duration else None
    return value if valid_weather_value(field, value) else None


class WeatherClient:
    def __init__(self, cache, fetch=None, sleep=time.sleep):
        self.cache = Path(cache)
        self.fetch = fetch or self._fetch
        self.sleep = sleep
        self.last_request = 0

    @staticmethod
    def _fetch(url):
        with urlopen(url, timeout=TIMEOUT_S) as response:
            return json.load(response)

    def observations(self, lat, lon, spans, fields=WEATHER_FIELDS):
        def date(t):
            return datetime.fromtimestamp(t, timezone.utc).date().isoformat()

        params = dict(
            latitude=round(lat, 5),
            longitude=round(lon, 5),
            start_date=date(spans[0][0]),
            end_date=date(spans[-1][1] + 3600),
            models=MODEL,
            timezone="GMT",
            timeformat="unixtime",
        )
        # Cache each variable independently so partial responses preserve known data.
        entries = {}
        observations = {}
        for field, variable in VARIABLES.items():
            request = dict(params, hourly=variable)
            key = sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
            path = self.cache / (key + ".json")
            entries[field] = (path, request)
            try:
                cached = json.loads(path.read_text(encoding="utf-8"))
                if cached["request"] == request:
                    value = mean_weather(cached["response"]["hourly"], spans, field)
                    if value is not None:
                        observations[field] = value
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                pass
        if all(field in observations for field in fields):
            return observations
        params["hourly"] = ",".join(VARIABLES.values())
        for attempt in range(ATTEMPTS):
            self.sleep(
                max(0, REQUEST_SPACING_S - (time.monotonic() - self.last_request))
            )
            self.last_request = time.monotonic()
            try:
                response = self.fetch(ENDPOINT + "?" + urlencode(params))
                hourly = response.get("hourly") if isinstance(response, dict) else None
                if not isinstance(hourly, dict):
                    break
                for field, variable in VARIABLES.items():
                    if field in observations:
                        continue
                    value = mean_weather(hourly, spans, field)
                    if value is None:
                        continue
                    observations[field] = value
                    path, request = entries[field]
                    atomic_json(
                        path,
                        dict(
                            request=request,
                            response=dict(
                                hourly={
                                    "time": hourly["time"],
                                    variable: [
                                        v if valid_weather_value(field, v) else None
                                        for v in hourly[variable]
                                    ],
                                }
                            ),
                            retrieved_utc=datetime.now(timezone.utc).isoformat(),
                        ),
                    )
                break
            except HTTPError as error:
                if error.code not in (429, 500, 502, 503, 504):
                    break
                if attempt + 1 < ATTEMPTS:
                    self.sleep(
                        min(
                            60,
                            max(
                                5 * (attempt + 1),
                                int(error.headers.get("Retry-After", "0")),
                            ),
                        )
                    )
            except (OSError, URLError, ValueError):
                if attempt + 1 < ATTEMPTS:
                    self.sleep(2 * (attempt + 1))
        return observations


def daily_weather(sessions):
    days = defaultdict(list)
    for s in sessions:
        if s.get("status") == "ok" and s.get("date"):
            days[s["date"]].append(s)
    result = []
    for day, runs in sorted(days.items()):
        daily = dict(date=day, total_sessions=len(runs))
        for field, count_field in zip(
            WEATHER_FIELDS, ("weather_sessions", "humidity_sessions")
        ):
            valid = [
                (s[field], s["measured_s"])
                for s in runs
                if valid_weather_value(field, s.get(field))
                and number(s.get("measured_s"))
                and s["measured_s"] > 0
            ]
            daily[count_field] = len(valid)
            daily[field] = (
                sum(value * duration for value, duration in valid)
                / sum(duration for _, duration in valid)
                if valid
                else None
            )
        result.append(daily)
    return result


def missing_fields(row):
    missing = []
    for field in WEATHER_FIELDS:
        try:
            value = float(row.get(field, ""))
        except (TypeError, ValueError):
            value = None
        if not valid_weather_value(field, value):
            missing.append(field)
    return missing


def enrich(root, *, notify=lambda **kw: None):
    from garmin_fit_sdk import Decoder, Stream
    from .classify_run import publication_lock, rename_directory

    root = Path(root).resolve()
    workspace = root / ".run"
    output = root / "data"
    workspace.mkdir(exist_ok=True)
    backup = workspace / "weather-previous"
    for path in (workspace, output, backup, workspace / "weather-cache"):
        if (
            path.is_symlink()
            or path.is_junction()
            or not path.resolve().is_relative_to(root)
        ):
            raise ValueError("Unsafe weather data path")
    client = WeatherClient(workspace / "weather-cache")
    with publication_lock(workspace / "data.lock", timeout=60):
        if backup.exists():
            if not output.exists():
                rename_directory(backup, output)
            else:
                published = json.loads(
                    (output / "manifest.json").read_text(encoding="utf-8")
                )
                for name, digest in published["hashes"].items():
                    if (
                        file_sha256((output / (name + ".csv")))
                        != digest
                    ):
                        raise ValueError(
                            "Cannot recover incomplete weather publication"
                        )
                remove_tree(backup, workspace)
        manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
        for name, digest in manifest["hashes"].items():
            if file_sha256((output / (name + ".csv"))) != digest:
                raise ValueError("Published data checksum mismatch")
        with (output / "sessions.csv").open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            fields = list(reader.fieldnames)
            sessions = list(reader)
        fields.extend(field for field in WEATHER_FIELDS if field not in fields)
        failures = []
        pending = [(s, missing_fields(s)) for s in sessions]
        pending = [(s, missing) for s, missing in pending if missing]
        updated = 0
        notify(stage="Updating weather", completed=0, total=len(pending))

        def result():
            missing = [s["session_id"] for s, _ in pending if missing_fields(s)]
            return dict(
                sessions=len(sessions),
                generation=manifest["generation"],
                enriched=len(sessions) - len(missing),
                requested=len(pending),
                updated=updated,
                missing=missing,
                errors=failures,
            )

        if not pending:
            return result()
        paths = {p.parent.name: p for p in (root / "uncategorized").rglob("*.fit")}
        for i, (session, missing) in enumerate(pending):
            try:
                payload = paths[session["session_id"]].read_bytes()
                messages, errors = Decoder(
                    Stream.from_byte_array(bytearray(payload))
                ).read()
                if errors:
                    raise ValueError(str(errors))
                location = session_location(messages)
                if location:
                    values = client.observations(*location, fields=missing)
                    changes = {
                        field: values[field] for field in missing if field in values
                    }
                    session.update(changes)
                    updated += bool(changes)
            except (OSError, ValueError, KeyError, TypeError) as error:
                failures.append(
                    dict(session_id=session["session_id"], error=str(error))
                )
            notify(stage="Updating weather", completed=i + 1, total=len(pending))
        if not updated:
            return result()
        stage = Path(tempfile.mkdtemp(prefix="weather-next-", dir=workspace))
        try:
            for name in manifest["hashes"]:
                if name != "sessions":
                    shutil.copy2(output / (name + ".csv"), stage / (name + ".csv"))
            with (stage / "sessions.csv").open(
                "w", encoding="utf-8", newline=""
            ) as stream:
                writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
                writer.writeheader()
                writer.writerows(sessions)
                stream.flush()
                os.fsync(stream.fileno())
            if "progress_generation" not in manifest:
                manifest["progress_generation"] = manifest.get(
                    "generation"
                ) or dataset_generation(manifest)
            manifest["hashes"]["sessions"] = file_sha256((stage / "sessions.csv"))
            manifest["schema_version"] = SCHEMA_VERSION
            manifest["weather"] = dict(model=MODEL, enriched=result()["enriched"])
            manifest["generation"] = dataset_generation(manifest)
            atomic_json(stage / "manifest.json", manifest)
            if backup.exists():
                raise ValueError("Unresolved weather publication backup")
            rename_directory(output, backup)
            try:
                rename_directory(stage, output)
            except BaseException:
                rename_directory(backup, output)
                raise
            remove_tree(backup, workspace)
        finally:
            if stage.exists() and stage.resolve().parent == workspace.resolve():
                remove_tree(stage, workspace)
        return result()
