"""Fastest reliable five-second passage on near-flat terrain."""

from bisect import bisect_left, bisect_right
from functools import lru_cache
from hashlib import sha256
from itertools import groupby
from math import ceil
from pathlib import Path
import json

from .elevation import ElevationProfile
from .hr_windows import continuous_tracks
from .progress_settings import SETTINGS
from .tables import iter_table, number
from .managed_files import atomic_json

WINDOW_S = 5
MAX_ELEVATION_RATIO = 0.01
MIN_HALF_SPEED_RATIO = 0.75
MAX_SAMPLE_SPEED_RATIO = 1.5
MIN_RECORDED_SPEED_RATIO = 0.75
SENSOR_LAG_S = 3


def best_passage(points):
    best = None
    for track in continuous_tracks(points):
        profile = ElevationProfile(track, SETTINGS.altitude_smoothing_s)
        for start in range(ceil(track.times[0]), int(track.times[-1] - WINDOW_S) + 1):
            end = start + WINDOW_S
            distance = track.area(track.distance, start, end)
            speed = distance / WINDOW_S
            if speed <= 0 or (best is not None and speed <= best["speed_mps"]):
                continue
            gain, loss = profile.totals(start, end)
            if gain is None or max(gain, loss) / distance > MAX_ELEVATION_RATIO:
                continue
            midpoint = start + WINDOW_S / 2
            halves = [
                track.area(track.distance, start, midpoint),
                track.area(track.distance, midpoint, end),
            ]
            if min(halves) / max(halves) < MIN_HALF_SPEED_RATIO:
                continue
            first = bisect_right(track.times, start)
            last = bisect_left(track.times, end)
            samples = track.points[first - 1 : last]
            # The trailing elevation average understates slopes at a track boundary.
            if start - track.times[0] < SETTINGS.altitude_smoothing_s:
                a, b = samples[0].get("altitude_m"), samples[-1].get("altitude_m")
                if number(a) and number(b) and abs(b - a) > MAX_ELEVATION_RATIO * distance:
                    continue
            # Reject distance jumps contradicted by the entire recorded speed trace.
            # Allow for sensor delay, but never borrow samples across a pause.
            stop = bisect_right(track.times, end + SENSOR_LAG_S) - 1
            observed = [p["speed_mps"] for p in track.points[first - 1:stop]
                        if number(p.get("speed_mps"))]
            if len(observed) >= WINDOW_S and max(observed) < speed * MIN_RECORDED_SPEED_RATIO:
                continue
            if any(
                p["distance_increment_m"] / p["valid_duration_s"]
                > MAX_SAMPLE_SPEED_RATIO * speed
                for p in samples
            ):
                continue
            best = dict(
                start_s=start, end_s=end, duration_s=WINDOW_S,
                distance_m=distance, speed_mps=speed,
                pace_s_per_km=1000 / speed, ascent_m=gain, descent_m=loss,
            )
    return best


@lru_cache(maxsize=2)
def load(directory, sample_hash, session_dates):
    from .classify_run import publication_lock

    directory = Path(directory)
    digest = sha256(json.dumps([sample_hash, session_dates]).encode())
    for name in (
        "maximum_speed.py", "tables.py", "hr_windows.py",
        "elevation.py", "progress_settings.py",
    ):
        digest.update((Path(__file__).parent / name).read_bytes())
    key = digest.hexdigest()
    cache = directory.parent / ".run/maximum-speed.json"
    with publication_lock(directory.parent / ".run/data.lock", timeout=120):
        manifest = json.loads((directory / 'manifest.json').read_text(encoding='utf-8'))
        if manifest['hashes']['samples'] != sample_hash:
            raise ValueError("Dataset updated. Reload the page.")
        try:
            saved = json.loads(cache.read_text(encoding='utf-8'))
            if saved.get('key') == key:
                return saved['record']
        except (OSError, ValueError, KeyError):
            pass
        dates = dict(session_dates)
        candidates = []
        for sid, points in groupby(
            iter_table(directory, 'samples'), lambda p: p['session_id']
        ):
            if sid not in dates:
                continue
            candidate = best_passage(points)
            if candidate:
                candidates.append(dict(candidate, session_id=sid, date=dates[sid]))
        ranking = sorted(candidates, key=lambda row: -row["speed_mps"])[:5]
        best = dict(ranking[0], ranking=ranking) if ranking else None
        try:
            atomic_json(cache, dict(key=key, record=best))
        except OSError:
            pass
        return best


def record(analytics):
    dates = tuple(
        (s['session_id'], s['date']) for s in analytics.sessions
        if s.get('status') == 'ok'
    )
    return load(str(analytics.directory), analytics.table_hashes['samples'], dates)
