"""GPS geometry cached independently of analytical tables and display labels."""

import csv
import json
import math
from datetime import datetime, date
from hashlib import sha256
from pathlib import Path

from garmin_fit_sdk import Decoder, Stream

from .classify_run import publication_lock
from .managed_files import atomic_json

VERSION = 1
SCALE = 180 / 2**31


def distance(a, b):
    lat1, lat2 = math.radians(a[0]), math.radians(b[0])
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2
    )
    return 12742000 * math.asin(min(1, math.sqrt(h)))


def simplify(points, tolerance):
    if len(points) < 3:
        return points
    latitude = math.radians(points[0][0])
    xy = [
        (
            math.radians(p[1]) * 6371000 * math.cos(latitude),
            math.radians(p[0]) * 6371000,
        )
        for p in points
    ]
    keep, pending = {0, len(points) - 1}, [(0, len(points) - 1)]
    while pending:
        a, b = pending.pop()
        x, y = xy[a]
        dx, dy = xy[b][0] - x, xy[b][1] - y
        length = dx * dx + dy * dy
        best, index = tolerance * tolerance, None
        for i in range(a + 1, b):
            t = (
                max(0, min(1, ((xy[i][0] - x) * dx + (xy[i][1] - y) * dy) / length))
                if length
                else 0
            )
            d = (xy[i][0] - x - t * dx) ** 2 + (xy[i][1] - y - t * dy) ** 2
            if d > best:
                best, index = d, i
        if index is not None:
            keep.add(index)
            pending.extend(((a, index), (index, b)))
    return [points[i] for i in sorted(keep)]


def extract(messages):
    events = sorted(
        (e["timestamp"], e.get("event_type", ""))
        for e in messages.get("event_mesgs", [])
        if e.get("event") == "timer" and isinstance(e.get("timestamp"), datetime)
    )
    segments, current = [], []
    previous = None
    running, index, broken = True, 0, False

    def flush():
        nonlocal current
        if len(current) > 1:
            segments.append(current)
        current = []

    for r in messages.get("record_mesgs", []):
        time = r.get("timestamp")
        if not isinstance(time, datetime) or previous and time <= previous[0]:
            continue
        while index < len(events) and events[index][0] <= time:
            stamp, kind = events[index]
            if kind.startswith("stop"):
                running = False
                broken = True
            elif kind == "start":
                running = True
            index += 1
        lat, lon = r.get("position_lat"), r.get("position_long")
        if not running or not all(
            isinstance(v, (int, float)) and math.isfinite(v) for v in (lat, lon)
        ):
            continue
        point = [lat * SCALE, lon * SCALE]
        if not -90 <= point[0] <= 90 or not -180 <= point[1] <= 180 or point == [0, 0]:
            continue
        gap = (time - previous[0]).total_seconds() if previous else 0
        if previous and distance(previous[1], point) > max(30, 12 * gap):
            flush()
            broken = True
            # Keep the preceding valid position to reject isolated GPS spikes.
            continue
        if broken or gap > 15:
            flush()
        current.append([round(point[0], 6), round(point[1], 6)])
        previous = (time, point)
        broken = False
    flush()
    return segments


def geometry(root, entry):
    source = (root / "uncategorized" / entry["file"]).resolve()
    if not source.is_relative_to((root / "uncategorized").resolve()):
        raise ValueError("Invalid route source.")
    payload = source.read_bytes()
    key = sha256(str(VERSION).encode() + payload).hexdigest()
    path = root / ".run/routes" / (key + ".json")
    if path.exists():
        return key, json.loads(path.read_bytes())
    messages, errors = Decoder(Stream.from_byte_array(bytearray(payload))).read()
    if errors:
        raise ValueError("Unable to decode route GPS.")
    detailed = [simplify(s, 3) for s in extract(messages)]
    overview = [simplify(s, 10) for s in detailed]
    points = [p for s in detailed for p in s]
    bounds = (
        [
            [min(p[0] for p in points), min(p[1] for p in points)],
            [max(p[0] for p in points), max(p[1] for p in points)],
        ]
        if points
        else None
    )
    value = dict(bounds=bounds, overview=overview, detailed=detailed)
    atomic_json(path, value)
    return key, value


def index(root, start="", end="", session=None):
    root = Path(root)
    for value in (start, end):
        if value and date.fromisoformat(value).isoformat() != value:
            raise ValueError("Invalid route date.")
    if start and end and start > end:
        raise ValueError("From must be before To.")
    registry = root / ".run/garmin-sync.json"
    entries = (
        json.loads(registry.read_bytes()).get("activities", {})
        if registry.exists()
        else {}
    )
    by_session = {Path(e["file"]).parts[0]: (aid, e) for aid, e in entries.items()}
    with publication_lock(root / ".run/data.lock"):
        with (root / "data/sessions.csv").open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
    result = []
    with publication_lock(root / ".run/routes.lock", timeout=60):
        cache_path = root / ".run/routes-index.json"
        cache = json.loads(cache_path.read_bytes()) if cache_path.exists() else {}
        changed = False
        for r in rows:
            sid = r["session_id"]
            if (
                sid not in by_session
                or session
                and session != sid
                or start
                and r["date"] < start
                or end
                and r["date"] > end
            ):
                continue
            aid, entry = by_session[sid]
            try:
                source = (root / "uncategorized" / entry["file"]).resolve()
                if not source.is_relative_to((root / "uncategorized").resolve()):
                    raise ValueError("Invalid route source.")
                stat = source.stat()
                signature = [VERSION, entry["file"], stat.st_size, stat.st_mtime_ns]
                item = cache.get(aid)
                if (
                    not item
                    or item["signature"] != signature
                    or not (root / ".run/routes" / (item["key"] + ".json")).exists()
                ):
                    key, g = geometry(root, entry)
                    item = dict(signature=signature, key=key, bounds=g["bounds"])
                    cache[aid] = item
                    changed = True
                key, g = item["key"], item
                result.append(
                    dict(
                        session_id=sid,
                        activity_id=aid,
                        key=key,
                        bounds=g["bounds"],
                        date=r["date"],
                        category=r["category"],
                        description=r["description"],
                        distance_m=float(r["distance_m"] or 0),
                        timer_s=float(r["timer_s"] or 0),
                    )
                )
            except (OSError, ValueError):
                result.append(
                    dict(
                        session_id=sid,
                        activity_id=aid,
                        bounds=None,
                        error="GPS unavailable",
                    )
                )
        if changed:
            atomic_json(cache_path, cache)
    return result


def batch(root, keys, detailed=False):
    if len(keys) > 50 or any(
        len(k) != 64 or any(c not in "0123456789abcdef" for c in k) for k in keys
    ):
        raise ValueError("Invalid route geometry keys.")
    return {
        k: json.loads((Path(root) / ".run/routes" / (k + ".json")).read_bytes())[
            "detailed" if detailed else "overview"
        ]
        for k in keys
    }
