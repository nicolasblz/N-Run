"""Find performances within individual sustained efforts, using CSV observations."""

import csv
import json
from collections import defaultdict
from datetime import date
from itertools import groupby
from statistics import median
from hashlib import sha256
from .tables import Track, TEXT
from .pipeline import code_hash
from .managed_files import atomic_json
from .time_windows import REFERENCE_HISTORY_DAYS

TARGETS = (1000, 5000, 10000, 21097.5, 42195)


def eligible_intervals(session, intervals, history):
    category = session["category"] or ""
    if session["status"] != "ok" or category.startswith("easy/") or category in {"speed", "sprint"}:
        return []
    work = [r for r in intervals if r["role"] == "work"]
    if work and not category.startswith("long/") and category != "other":
        return work
    if category.startswith("performance/"):
        return [r for r in intervals if r["role"] == "steady"]
    # A steady long run must show sustained intensity relative to recent easy runs.
    recent = [
        s
        for s in history
        if s["status"] == "ok"
        and s["category"] == "easy/easy_run"
        and 0
        < (date.fromisoformat(session["date"]) - date.fromisoformat(s["date"])).days
        <= REFERENCE_HISTORY_DAYS
    ]
    if len({s["date"] for s in recent}) < 3:
        return []
    easy_speed = median(s["measured_distance_m"] / s["measured_s"] for s in recent)
    hrs = [s["avg_heart_rate_bpm"] for s in recent if s["avg_heart_rate_bpm"]]
    return [
        r
        for r in (work or intervals)
        if r["role"] in ("steady", "work")
        and r["speed_mps"] >= 1.15 * easy_speed
        and hrs
        and r["avg_heart_rate_bpm"] is not None
        and r["avg_heart_rate_bpm"] >= median(hrs) + 5
    ]


def clip_points(points, start, end):
    clipped = []
    for p in points:
        b = min(end, p["elapsed_s"])
        a = max(start, p["elapsed_s"] - p["valid_duration_s"])
        if b <= a:
            continue
        clipped.append(
            dict(
                p,
                elapsed_s=b,
                valid_duration_s=b - a,
                distance_increment_m=p["distance_increment_m"]
                * (b - a)
                / p["valid_duration_s"],
            )
        )
    return clipped


def select_efforts(
    directory, sessions, intervals, *, use_cache=True, notify=lambda **kw: None
):
    groups = defaultdict(list)
    for r in intervals:
        groups[r["session_id"]].append(r)
    by_id = {s["session_id"]: s for s in sessions}
    allowed = {
        s["session_id"]: eligible_intervals(s, groups[s["session_id"]], sessions)
        for s in sessions
    }
    classification_path = directory.parent / "categorized/manifest.json"
    if classification_path.exists():
        classification = json.loads(classification_path.read_text(encoding="utf-8"))
        for entry in classification["activities"]:
            event = entry.get("event")
            if not event or event["event"]["type"] != "test":
                continue
            sid = entry["source"].split("/")[0]
            effort = event["effort"]
            allowed[sid] = [
                dict(
                    r,
                    start_s=max(r["start_s"], effort["start_s"]),
                    end_s=min(r["end_s"], effort["end_s"]),
                )
                for r in allowed.get(sid, [])
                if min(r["end_s"], effort["end_s"])
                > max(r["start_s"], effort["start_s"])
            ]
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    fingerprints = manifest.get("session_fingerprints", {})
    model_key = code_hash("efforts")
    keys = {
        sid: sha256(
            json.dumps(
                dict(
                    source=fingerprints.get(sid),
                    code=model_key,
                    targets=TARGETS,
                    intervals=rows,
                    date=by_id[sid]["date"],
                    description=by_id[sid]["description"],
                ),
                sort_keys=True,
            ).encode()
        ).hexdigest()
        for sid, rows in allowed.items()
        if rows and sid in fingerprints
    }
    cache = directory.parent / ".run/efforts-cache.json"
    previous = {}
    entries = {}
    if use_cache:
        try:
            stored = json.loads(cache.read_text(encoding="utf-8"))
            if (
                stored["digest"]
                == sha256(
                    json.dumps(
                        stored["entries"], sort_keys=True, allow_nan=False
                    ).encode()
                ).hexdigest()
            ):
                previous = stored["entries"]
        except (OSError, ValueError, KeyError, TypeError):
            pass
    if (use_cache and all(not rows or sid in keys for sid, rows in allowed.items())
            and all(previous.get(sid, {}).get("key") == key for sid, key in keys.items())):
        notify(completed=len(sessions), total=len(sessions))
        return [row for sid, entry in previous.items() if sid in keys for row in entry["rows"]]
    result = []
    notify(completed=0, total=len(sessions))
    with (directory / "samples.csv").open(encoding="utf-8", newline="") as stream:
        for index, (sid, rows) in enumerate(
            groupby(csv.DictReader(stream), key=lambda r: r["session_id"])
        ):
            if index:
                notify(completed=index, total=len(sessions))
            if not allowed.get(sid):
                for _ in rows:
                    pass
                continue
            saved = previous.get(sid, {})
            if sid in keys and saved.get("key") == keys[sid]:
                for _ in rows:
                    pass
                result.extend(saved["rows"])
                entries[sid] = saved
                continue
            points = [
                {k: (v if k in TEXT else float(v)) if v else None for k, v in r.items()}
                for r in rows
            ]
            tracks = []
            for interval in allowed[sid]:
                pts = clip_points(
                    [
                        p
                        for p in points
                        if p["chain_id"] == interval["chain_id"]
                        and p["valid_duration_s"]
                    ],
                    interval["start_s"],
                    interval["end_s"],
                )
                if pts:
                    tracks.append(Track(pts))
            selected = []
            for target in TARGETS:
                candidates = [t.best("distance", target) for t in tracks]
                candidates = [r for r in candidates if r]
                if candidates:
                    best = min(candidates, key=lambda r: r["duration_s"])
                    selected.append(
                        dict(
                            best,
                            session_id=sid,
                            date=by_id[sid]["date"],
                            description=by_id[sid]["description"],
                            target_value=target,
                            target_unit="distance",
                        )
                    )
            result.extend(selected)
            if sid in keys:
                entries[sid] = dict(key=keys[sid], rows=selected)
    atomic_json(
        cache,
        dict(
            entries=entries,
            digest=sha256(
                json.dumps(entries, sort_keys=True, allow_nan=False).encode()
            ).hexdigest(),
        ),
    )
    notify(completed=len(sessions), total=len(sessions))
    return result
