"""Daily running dynamics at a fixed speed from stable, nonoverlapping passages."""

from collections import defaultdict
from datetime import date, timedelta
from functools import lru_cache
from hashlib import sha256
from itertools import groupby
from math import ceil, isfinite, sqrt
from pathlib import Path
import json
import os
import tempfile

from .elevation import ElevationProfile
from .hr_windows import continuous_tracks
from .progress_settings import SETTINGS
from .tables import iter_table, number
from .time_windows import RECENT_HISTORY_DAYS

METRICS = (
    "cadence_spm",
    "step_length_m",
    "vertical_oscillation_mm",
    "vertical_ratio_pct",
    "contact_time_ms",
)

TARGET_PACE_S = 390
TARGET_PACES_S = (240, 300, TARGET_PACE_S)
PACE_RADIUS_S = 30
MIN_SESSIONS = 5
LOCAL_PACE_RADIUS_S = 15
MIN_LOCAL_DAY_DURATION_S = 60
MIN_LOCAL_DAYS = 3
MIN_LOCAL_DURATION_S = 1200
MAX_LOCAL_AGE_DAYS = 14
MIN_DURATION_S = 300
HALF_LIFE_DAYS = RECENT_HISTORY_DAYS / 2


def extract(points, target_pace_s=TARGET_PACE_S):
    for track in continuous_tracks(points):
        profile = ElevationProfile(track, SETTINGS.altitude_smoothing_s)
        start = ceil(max(SETTINGS.warmup_s, track.times[0]))
        while start + SETTINGS.window_s <= track.times[-1]:
            end = start + SETTINGS.window_s
            distance = track.area(track.distance, start, end)
            if distance <= 0:
                start += 1
                continue
            pace = 1000 * SETTINGS.window_s / distance
            if (
                not target_pace_s - PACE_RADIUS_S
                <= pace
                <= target_pace_s + PACE_RADIUS_S
            ):
                start += 1
                continue
            gain, loss = profile.totals(start, end)
            if (
                gain is None
                or gain / distance > SETTINGS.max_ascent_ratio
                or loss / distance > SETTINGS.max_descent_ratio
            ):
                start += 1
                continue
            speeds = [
                track.area(track.distance, t, t + 10) / 10
                for t in range(start, end, 10)
            ]
            mean = sum(speeds) / len(speeds)
            cv = sqrt(sum((v - mean) ** 2 for v in speeds) / len(speeds)) / mean
            if cv > SETTINGS.max_speed_cv:
                start += 1
                continue
            values = {}
            for metric in METRICS:
                covered = track.area(track.coverage[metric], start, end)
                value = (
                    track.area(track.integrals[metric], start, end) / covered
                    if covered >= SETTINGS.window_s - 1e-9
                    else None
                )
                values[metric] = value if number(value) and value > 0 else None
            if not any(value is not None for value in values.values()):
                start += 1
                continue
            yield dict(
                speed_mps=distance / SETTINGS.window_s,
                duration_s=SETTINGS.window_s,
                **values,
            )
            start = end


def estimate(rows, day, metric="cadence_spm", target_pace_s=TARGET_PACE_S):
    lower = day - timedelta(days=RECENT_HISTORY_DAYS - 1)
    selected = [
        r
        for r in rows
        if lower <= date.fromisoformat(r["date"]) <= day
        and r.get("target_pace_s", TARGET_PACE_S) == target_pace_s
        and number(r.get(metric))
        and r[metric] > 0
    ]
    totals = defaultdict(float)
    for row in selected:
        totals[row["session_id"]] += row["duration_s"]
    if len(totals) < MIN_SESSIONS or sum(totals.values()) < MIN_DURATION_S:
        return None
    local_days = defaultdict(float)
    for row in selected:
        if abs(1000 / row["speed_mps"] - target_pace_s) <= LOCAL_PACE_RADIUS_S:
            local_days[row["date"]] += row["duration_s"]
    if (
        sum(v >= MIN_LOCAL_DAY_DURATION_S for v in local_days.values()) < MIN_LOCAL_DAYS
        or sum(local_days.values()) < MIN_LOCAL_DURATION_S
        or (day - date.fromisoformat(max(local_days))).days > MAX_LOCAL_AGE_DAYS
    ):
        return None
    target = 1000 / target_pace_s
    xs = [r["speed_mps"] - target for r in selected]
    if min(xs) > 0 or max(xs) < 0:
        return None
    weights = [
        r["duration_s"]
        / totals[r["session_id"]]
        * 2 ** (-(day - date.fromisoformat(r["date"])).days / HALF_LIFE_DAYS)
        for r in selected
    ]
    total = sum(weights)
    mx = sum(w * x for w, x in zip(weights, xs)) / total
    my = sum(w * r[metric] for w, r in zip(weights, selected)) / total
    variance = sum(w * (x - mx) ** 2 for w, x in zip(weights, xs))
    slope = (
        sum(w * (x - mx) * (r[metric] - my) for w, x, r in zip(weights, xs, selected))
        / variance
        if variance > 1e-10
        else 0
    )
    prediction = my - slope * mx
    return prediction if isfinite(prediction) and prediction > 0 else None


@lru_cache(maxsize=2)
def observations(directory, sample_hash, session_dates):
    directory = Path(directory)
    from .classify_run import publication_lock

    dependencies = [
        "running_dynamics.py",
        "tables.py",
        "hr_windows.py",
        "elevation.py",
        "progress_settings.py",
        "time_windows.py",
    ]
    digest = sha256()
    for name in dependencies:
        digest.update((Path(__file__).parent / name).read_bytes())
    digest.update(json.dumps([sample_hash, session_dates]).encode())
    key = digest.hexdigest()
    cache = directory.parent / ".run/running-dynamics-windows.json"
    with publication_lock(directory.parent / ".run/data.lock", timeout=120):
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        if manifest["hashes"]["samples"] != sample_hash:
            raise ValueError("Dataset updated. Reload the page.")
        try:
            saved = json.loads(cache.read_text(encoding="utf-8"))
            if saved.get("key") == key:
                return saved["rows"]
        except (OSError, ValueError):
            pass
        dates = dict(session_dates)
        rows = []
        for sid, group in groupby(
            iter_table(directory, "samples"), lambda p: p["session_id"]
        ):
            if sid in dates:
                points = list(group)
                for target in TARGET_PACES_S:
                    rows.extend(
                        dict(r, session_id=sid, date=dates[sid], target_pace_s=target)
                        for r in extract(points, target)
                    )
        stage = None
        try:
            cache.parent.mkdir(exist_ok=True)
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=cache.parent, delete=False
            ) as stream:
                stage = stream.name
                json.dump(dict(key=key, rows=rows), stream, allow_nan=False)
            os.replace(stage, cache)
        except OSError:
            pass
        finally:
            if stage:
                Path(stage).unlink(missing_ok=True)
        return rows


def progress(directory, sessions, sample_hash, as_of):
    dates = tuple(
        (s["session_id"], s["date"])
        for s in sessions
        if s.get("status") == "ok" and s.get("date")
    )
    from .result_cache import cached_result

    def build():
        return dict(through=as_of.isoformat(),
                    days=_daily_progress(str(directory), sample_hash, dates, as_of))

    def update(saved):
        through = date.fromisoformat(saved["through"])
        if through >= as_of:
            return saved
        added = _daily_progress(str(directory), sample_hash, dates, as_of,
                                start=through + timedelta(days=1))
        return dict(through=as_of.isoformat(), days=saved["days"] + added)

    saved = cached_result(Path(directory).parent / ".run/running-dynamics-progress.json",
                          [sample_hash, dates], build, update=update)
    return [day for day in saved["days"] if day["date"] <= as_of.isoformat()]


@lru_cache(maxsize=2)
def _daily_progress(directory, sample_hash, dates, as_of, *, start=None):
    rows = observations(directory, sample_hash, dates)
    if not dates:
        return []
    by_target = {
        target: [r for r in rows if r["target_pace_s"] == target]
        for target in TARGET_PACES_S
    }
    cursor = max(min(date.fromisoformat(day) for _, day in dates), start or date.min)
    result = []
    while cursor <= as_of:
        lower = (cursor - timedelta(days=RECENT_HISTORY_DAYS - 1)).isoformat()
        upper = cursor.isoformat()
        windows = {
            target: [r for r in observations if lower <= r["date"] <= upper]
            for target, observations in by_target.items()
        }
        result.append(
            dict(
                date=cursor.isoformat(),
                paces={
                    str(target): {
                        metric: estimate(windows[target], cursor, metric, target)
                        for metric in METRICS
                    }
                    for target in TARGET_PACES_S
                },
            )
        )
        cursor += timedelta(days=1)
    return result
