"""Recorded summaries and laps, independent of inferred workout structure."""

import json
from datetime import datetime
from hashlib import sha256
from itertools import groupby
from math import ceil
from pathlib import Path

from garmin_fit_sdk import Decoder, Stream

from .classify_run import publication_lock
from .elevation import ElevationProfile
from .tables import METRICS, Track, number
from .managed_files import atomic_json

VERSION = 3
FIELDS = {
    "avg_heart_rate_bpm": ("avg_heart_rate", 1),
    "max_heart_rate_bpm": ("max_heart_rate", 1),
    "ascent_m": ("total_ascent", 1),
    "descent_m": ("total_descent", 1),
    "avg_step_length_m": ("avg_step_length", 0.001),
    "avg_vertical_oscillation_mm": ("avg_vertical_oscillation", 1),
    "avg_vertical_ratio_pct": ("avg_vertical_ratio", 1),
    "avg_contact_time_ms": ("avg_stance_time", 1),
}


def valid(value):
    return number(value) and value >= 0


def sprint_estimates(work, laps, points):
    """Interpolate the first crossing of each lap distance, without bridging gaps."""
    starts = {lap["start_s"]: lap for lap in laps if lap.get("intensity") == "active"}
    samples = {p["elapsed_s"]: p for p in points}
    estimates = []
    for effort in work:
        start = effort["start_s"]
        lap = starts.get(start)
        if not (lap and lap.get("recorded_distance")
                and abs(lap["end_s"] - effort["end_s"]) < 1):
            lap = effort
        distance = lap["distance_m"]
        chain = samples.get(start, {}).get("chain_id")
        elapsed = None
        metres = 0
        for second in range(1, ceil(lap["end_s"] - start) + 1):
            point = samples.get(start + second)
            if not point or chain is None or point["chain_id"] != chain:
                break
            step = point["distance_increment_m"]
            if point["valid_duration_s"] != 1 or not valid(step):
                break
            if metres < distance <= metres + step:
                elapsed = second - 1 + (distance - metres) / step
                break
            metres += step
        estimates.append(dict(start_s=start, distance_m=distance, duration_s=elapsed))
    return estimates


def recorded_lap_rows(messages, origin):
    if isinstance(origin, datetime):
        for index, lap in enumerate(messages.get("lap_mesgs", []), 1):
            start = lap.get("start_time")
            elapsed = lap.get("total_elapsed_time")
            if isinstance(start, datetime) and valid(elapsed):
                offset = (start - origin).total_seconds()
                yield index, lap, offset, offset + elapsed


def lap_distances(source):
    messages = decode(source.read_bytes())
    sessions = messages.get("session_mesgs", [])
    origin = sessions[0].get("start_time") if sessions else None
    return {
        str(index): lap["total_distance"]
        for index, lap, _, _ in recorded_lap_rows(messages, origin)
        if valid(lap.get("total_distance"))
    }


def recorded_summary(message, fallback):
    result = dict(fallback)
    for key, (source, scale) in FIELDS.items():
        value = message.get(source)
        if valid(value):
            result[key] = value * scale
    cadence = message.get("avg_cadence")
    if not valid(cadence):
        cadence = message.get("avg_running_cadence")
    fraction = message.get("avg_fractional_cadence")
    if valid(cadence):
        result["avg_cadence_spm"] = 2 * (cadence + (fraction if valid(fraction) else 0))
    for key, source in (
        ("duration_s", "total_timer_time"),
        ("distance_m", "total_distance"),
    ):
        if valid(message.get(source)):
            result[key] = message[source]
    seconds, distance = result.get("duration_s"), result.get("distance_m")
    result["pace_s_per_km"] = (
        1000 * seconds / distance
        if valid(seconds) and valid(distance) and distance > 0
        else None
    )
    return result


def aggregate_laps(laps):
    result = dict(laps[0], end_s=laps[-1]["end_s"], children=laps)
    for key in ("duration_s", "distance_m", "ascent_m", "descent_m"):
        values = [lap.get(key) for lap in laps]
        result[key] = sum(values) if all(valid(v) for v in values) else None
    result["max_heart_rate_bpm"] = max(
        (
            lap["max_heart_rate_bpm"]
            for lap in laps
            if valid(lap.get("max_heart_rate_bpm"))
        ),
        default=None,
    )
    for key in ("avg_" + key for key in METRICS):
        available = [
            lap for lap in laps if valid(lap.get(key)) and valid(lap.get("duration_s"))
        ]
        seconds = sum(lap["duration_s"] for lap in available)
        result[key] = (
            sum(lap[key] * lap["duration_s"] for lap in available) / seconds
            if seconds
            else None
        )
    return recorded_summary({}, result)


def group_laps(laps, steps):
    groups = []
    for lap in laps:
        index, role = lap.get("step_index"), lap.get("intensity")
        matched = index in steps and steps[index].get("intensity") == role
        previous = groups[-1][-1] if groups else None
        if (
            matched
            and role in ("active", "interval", "recovery", "rest")
            and previous
            and previous.get("step_index") == index
            and previous.get("intensity") == role
            and abs(lap["start_s"] - previous["end_s"]) <= 2
        ):
            groups[-1].append(lap)
        else:
            groups.append([lap])
    return [aggregate_laps(group) if len(group) > 1 else group[0] for group in groups]


def elevation_profiles(points):
    return [
        (track, ElevationProfile(track, 5))
        for track in (
            Track(list(rows))
            for _, rows in groupby(
                (
                    p
                    for p in points
                    if p.get("chain_id") is not None
                    and (p.get("valid_duration_s") or 0) > 0
                ),
                key=lambda p: p["chain_id"],
            )
        )
    ]


def elevation_totals(profiles, start, end):
    totals = [
        profile.totals(max(start, track.times[0]), min(end, track.times[-1]))
        for track, profile in profiles
        if min(end, track.times[-1]) > max(start, track.times[0])
    ]
    return {
        key: sum(value[i] for value in totals)
        if totals and all(value[i] is not None for value in totals)
        else None
        for i, key in enumerate(("ascent_m", "descent_m"))
    }


def enrich_intervals(points, intervals):
    profiles = elevation_profiles(points)
    return [
        dict(
            interval,
            **elevation_totals(profiles, interval["start_s"], interval["end_s"]),
        )
        for interval in intervals
    ]


def extract(messages, points):
    sessions = messages.get("session_mesgs", [])
    session = sessions[0] if sessions else {}
    origin = session.get("start_time")
    profiles = elevation_profiles(points)

    def fallback(start, end):
        result = {}
        pieces = [
            (t, max(start, t.times[0]), min(end, t.times[-1]), profile)
            for t, profile in profiles
            if min(end, t.times[-1]) > max(start, t.times[0])
        ]
        if not pieces:
            return result
        result["duration_s"] = sum(b - a for _, a, b, _ in pieces)
        result["distance_m"] = sum(t.area(t.distance, a, b) for t, a, b, _ in pieces)
        for key in METRICS:
            covered = sum(t.area(t.coverage[key], a, b) for t, a, b, _ in pieces)
            result["avg_" + key] = (
                sum(t.area(t.integrals[key], a, b) for t, a, b, _ in pieces) / covered
                if covered
                else None
            )
        result["max_heart_rate_bpm"] = max(
            (
                p["heart_rate_bpm"]
                for t, a, b, _ in pieces
                for p in t.points
                if p["elapsed_s"] > a
                and p["elapsed_s"] - p["valid_duration_s"] < b
                and number(p.get("heart_rate_bpm"))
            ),
            default=None,
        )
        totals = [profile.totals(a, b) for _, a, b, profile in pieces]
        for i, key in enumerate(("ascent_m", "descent_m")):
            result[key] = (
                sum(v[i] for v in totals)
                if all(v[i] is not None for v in totals)
                else None
            )
        return result

    end = max((p["elapsed_s"] for p in points), default=0)
    summary = recorded_summary(session, fallback(0, end))
    laps = []
    for index, lap, a, b in recorded_lap_rows(messages, origin):
        laps.append(
            dict(
                recorded_summary(lap, fallback(a, b)),
                lap_number=index,
                start_s=a,
                end_s=b,
                step_index=lap.get("wkt_step_index"),
                intensity=lap.get("intensity"),
                recorded_distance=valid(lap.get("total_distance")),
            )
        )
    steps = {
        step.get("message_index"): step
        for step in messages.get("workout_step_mesgs", [])
        if step.get("message_index") is not None
    }
    return dict(
        recorded_summary=summary,
        recorded_laps=laps,
        recorded_groups=group_laps(laps, steps),
    )


def decode(payload):
    messages, errors = Decoder(Stream.from_byte_array(bytearray(payload))).read()
    if errors:
        raise ValueError("Unable to decode recorded laps")
    return messages


def load(root, sid, points):
    root = Path(root)
    registry = root / ".run/garmin-sync.json"
    entries = (
        json.loads(registry.read_bytes()).get("activities", {})
        if registry.exists()
        else {}
    )
    entry = next((e for e in entries.values() if Path(e["file"]).parts[0] == sid), None)
    if not entry:
        return extract({}, points)
    source = (root / "uncategorized" / entry["file"]).resolve()
    if not source.is_relative_to((root / "uncategorized").resolve()):
        raise ValueError("Invalid activity source")
    payload = source.read_bytes()
    key = sha256(str(VERSION).encode() + payload).hexdigest()
    cache = root / ".run/session-details" / (key + ".json")
    with publication_lock(root / ".run/session-details.lock"):
        if cache.exists():
            return json.loads(cache.read_bytes())
        result = extract(decode(payload), points)
        atomic_json(cache, result)
        return result
