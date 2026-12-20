import csv
from dataclasses import asdict
import json
import os
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import timezone
from hashlib import sha256
from itertools import groupby
from pathlib import Path
from statistics import pstdev
from zoneinfo import ZoneInfo

from garmin_fit_sdk import Decoder, Stream
from .fitio import chronological_records, measurements
from .classification import CUT_SHORT_INTERVAL_RULE
from .checksums import file_sha256
from .classify_run import publication_lock, rename_directory
from .tables import METRICS, SCHEMAS, SCHEMA_VERSION, WEATHER_FIELDS, Track, number
from .session_labels import canonical_label
from .easy_runs import CONTINUOUS_EASY_CATEGORIES
from .hr_score import SCORE_VERSION, dataset_generation, score_workouts, session_bands
from .managed_files import atomic_json, remove_tree

TIME_TARGETS = (30, 60, 120, 180, 300, 360, 600, 720, 1200, 1800, 2700, 3600)
DISTANCE_TARGETS = (400, 1000, 3000, 5000, 10000, 21097.5, 42195)


def initialize_empty(root):
    """Allow the first synchronization to be started from an empty website."""
    import tempfile
    from .progress_settings import SETTINGS
    from .config import load_config

    root = Path(root).resolve()
    workspace = root / ".run"
    workspace.mkdir(exist_ok=True)
    output = root / "data"
    if output.is_symlink() or output.is_junction():
        raise ValueError("Unsafe data directory.")
    with publication_lock(workspace / "data.lock", timeout=60):
        if (output / "manifest.json").exists():
            return
        if output.exists() and any(output.iterdir()):
            raise ValueError("Incomplete existing dataset.")
        stage = Path(tempfile.mkdtemp(prefix="empty-data-", dir=workspace))
        try:
            for name, fields in SCHEMAS.items():
                with (stage / (name + ".csv")).open(
                    "w", encoding="utf-8", newline=""
                ) as stream:
                    csv.writer(stream, lineterminator="\n").writerow(fields)
            hashes = {name: file_sha256((stage / (name + ".csv"))) for name in SCHEMAS}
            manifest = dict(
                schema_version=SCHEMA_VERSION,
                progress_settings=asdict(SETTINGS),
                progress_fingerprint=SETTINGS.fingerprint(),
                hr_window_counts={},
                timezone=load_config(root).timezone,
                counts={name: 0 for name in SCHEMAS},
                hashes=hashes,
                errors=[],
                time_targets_s=TIME_TARGETS,
                distance_targets_m=DISTANCE_TARGETS,
            )
            manifest["hr_scores"] = {}
            manifest["hr_progress_scores"] = {}
            manifest["hr_score_bands"] = {}
            manifest["generation"] = dataset_generation(manifest)
            atomic_json(stage / "manifest.json", manifest)
            if output.exists():
                output.rmdir()
            rename_directory(stage, output)
        finally:
            remove_tree(stage, workspace)


def sample_rows(messages, sid):
    samples, metadata = measurements(messages)
    by_end = {s.end: s for s in samples}
    origin = messages["session_mesgs"][0]["start_time"]
    events = sorted(
        (e["timestamp"], e.get("event_type", ""))
        for e in messages.get("event_mesgs", [])
        if e.get("event") == "timer" and e.get("timestamp") is not None
    )
    event_index = 0
    active = True
    rows = []

    def get(r, key, scale=1):
        v = r.get(key)
        return v * scale if number(v) else None

    for index, r in enumerate(chronological_records(messages.get("record_mesgs", []))):
        t = (r["timestamp"] - origin).total_seconds()
        s = by_end.get(t)
        while event_index < len(events) and events[event_index][0] <= r["timestamp"]:
            kind = events[event_index][1]
            if kind == "start":
                active = True
            elif kind.startswith("stop"):
                active = False
            event_index += 1
        cadence = get(r, "cadence")
        hr = get(r, "heart_rate")
        row = dict(
            session_id=sid,
            sample_index=index,
            timestamp=r["timestamp"].isoformat(),
            elapsed_s=t,
            distance_m=get(r, "distance"),
            speed_mps=get(r, "enhanced_speed")
            if number(r.get("enhanced_speed"))
            else get(r, "speed"),
            heart_rate_bpm=hr if hr is not None and 0 < hr <= 250 else None,
            cadence_spm=2 * (cadence + (get(r, "fractional_cadence") or 0))
            if cadence is not None
            else None,
            power_w=get(r, "power"),
            step_length_m=get(r, "step_length", 0.001),
            contact_time_ms=get(r, "stance_time"),
            vertical_oscillation_mm=get(r, "vertical_oscillation"),
            vertical_ratio_pct=get(r, "vertical_ratio"),
            respiration_bpm=get(r, "enhanced_respiration_rate"),
            altitude_m=get(r, "enhanced_altitude")
            if number(r.get("enhanced_altitude"))
            else get(r, "altitude"),
            timer_active=int(active),
            chain_id=s.chain if s else None,
            valid_duration_s=s.seconds if s else 0,
            distance_increment_m=s.distance if s else 0,
        )
        rows.append(row)
    if len(rows) != len(messages.get("record_mesgs", [])):
        raise ValueError("Missing or nonchronological record timestamps")
    tracks = [
        Track(list(points))
        for _, points in groupby(
            (r for r in rows if r["valid_duration_s"] > 0), key=lambda r: r["chain_id"]
        )
    ]
    return rows, tracks, metadata


def interval_rows(sid, tracks, description, messages, *, category=None):
    pattern = description.get("recorded_workout") or description.get("pattern", {})
    if category in CONTINUOUS_EASY_CATEGORIES:
        pattern = {}
    efforts = pattern.get("efforts", [])
    gaps = pattern.get("gaps", [])
    dimensions = (
        pattern.get("dimensions")
        or description.get("program_match", {}).get("dimensions")
        or []
    )
    splits = set(pattern.get("series_splits", []))
    markers = []
    series = 1
    rep = 0
    for i, e in enumerate(efforts):
        if i in splits:
            series += 1
            rep = 0
        rep += 1
        unit, value = dimensions[i] if i < len(dimensions) else (None, None)
        markers.append((e["start"], e["end"], "work", series, rep, unit, value))
    for gap in gaps:
        if gap:
            markers.append(
                (gap["start"], gap["end"], "recovery", None, None, None, None)
            )
    # Target speeds are only attached when a recorded lap actually identifies a step.
    steps = {s.get("message_index"): s for s in messages.get("workout_step_mesgs", [])}
    origin = messages["session_mesgs"][0]["start_time"]
    laps = messages.get("lap_mesgs", [])
    out = []
    last_work = None
    for track in tracks:
        lo, hi = track.times[0], track.times[-1]
        cuts = sorted(
            {lo, hi} | {v for marker in markers for v in marker[:2] if lo < v < hi}
        )
        for a, b in zip(cuts, cuts[1:]):
            mid = (a + b) / 2
            mark = next((m for m in markers if m[0] <= mid < m[1]), None)
            if mark:
                _, _, role, series, rep, unit, value = mark
            else:
                role = (
                    "steady"
                    if not efforts
                    else "warm_up"
                    if mid < efforts[0]["start"]
                    else "cool_down"
                    if mid >= efforts[-1]["end"]
                    else "transition"
                )
                series = rep = unit = value = None
            iid = f"{sid}:i{len(out) + 1}"
            row = dict(
                interval_id=iid,
                session_id=sid,
                **track.detail(a, b),
                chain_id=track.points[0]["chain_id"],
                role=role,
                series_index=series,
                repetition_index=rep,
                nominal_unit=unit,
                nominal_value=value,
                recovery_for=last_work if role == "recovery" else None,
            )
            if role == "work":
                last_work = iid
            for lap in laps:
                if not lap.get("start_time"):
                    continue
                start = (lap["start_time"] - origin).total_seconds()
                if start <= mid < start + lap.get("total_elapsed_time", 0):
                    step = steps.get(lap.get("wkt_step_index"), {})
                    row["target_speed_low_mps"] = step.get("custom_target_speed_low")
                    row["target_speed_high_mps"] = step.get("custom_target_speed_high")
                    break
            out.append(row)
    return out


def best_rows(sid, tracks):
    out = []
    for unit, targets in [("time", TIME_TARGETS), ("distance", DISTANCE_TARGETS)]:
        for target in targets:
            winners = [(t.best(unit, target), t) for t in tracks]
            winners = [(r, t) for r, t in winners if r]
            if not winners:
                continue
            row, track = max(winners, key=lambda pair: pair[0]["speed_mps"])
            out.append(
                dict(
                    effort_id=f"{sid}:b{len(out) + 1}",
                    session_id=sid,
                    **row,
                    chain_id=track.points[0]["chain_id"],
                    target_unit=unit,
                    target_value=target,
                )
            )
    return out


def session_row(
    sid, tracks, metadata, description, classification, messages, intervals, tz
):
    session = messages["session_mesgs"][0]
    total = sum(t.times[-1] - t.times[0] for t in tracks)
    distance = sum(t.distance[-1] for t in tracks)
    category = classification["category"]
    whole_run = (
        category == "long/steady"
        or category in CONTINUOUS_EASY_CATEGORIES
        or classification.get("rule") == CUT_SHORT_INTERVAL_RULE
    )
    label = canonical_label(
        description,
        category,
        metadata["distance_m"],
        metadata["timer_seconds"],
        (classification.get("event") or {}).get("effort"),
        whole_run=whole_run,
    )
    row = dict(
        session_id=sid,
        start_utc=session["start_time"].astimezone(timezone.utc).isoformat(),
        date=session["start_time"].astimezone(ZoneInfo(tz)).date().isoformat(),
        title=classification.get("title"),
        category=category,
        description=label,
        structure_label=label
        if whole_run
        else description["structure_label"].replace("×", "x"),
        recovery_label=None if whole_run else description.get("recovery_label"),
        status="ok",
        elapsed_s=metadata["elapsed_seconds"],
        timer_s=metadata["timer_seconds"],
        measured_s=total,
        distance_m=metadata["distance_m"],
        measured_distance_m=distance,
        pace_s_per_km=1000 * metadata["timer_seconds"] / metadata["distance_m"],
        measurement_coverage=total / metadata["timer_seconds"],
    )
    for key in METRICS:
        covered = sum(t.coverage[key][-1] for t in tracks)
        row["avg_" + key] = (
            sum(t.integrals[key][-1] for t in tracks) / covered if covered else None
        )
        if key == "heart_rate_bpm":
            row["hr_coverage"] = covered / total
    row["max_heart_rate_bpm"] = max(
        (
            p["heart_rate_bpm"]
            for t in tracks
            for p in t.points
            if number(p.get("heart_rate_bpm"))
        ),
        default=None,
    )
    for key, fitkey in {
        "ascent_m": "total_ascent",
        "descent_m": "total_descent",
        "aerobic_effect": "total_training_effect",
        "anaerobic_effect": "total_anaerobic_training_effect",
        "training_load_peak": "training_load_peak",
        "workout_rpe": "workout_rpe",
        "workout_feel": "workout_feel",
    }.items():
        row[key] = session.get(fitkey)
    work = [r for r in intervals if r["role"] == "work"]
    row.update(
        series_count=len({r["series_index"] for r in work}),
        repetition_count=len(
            {(r["series_index"], r["repetition_index"]) for r in work}
        ),
        work_s=sum(r["duration_s"] for r in work),
        work_distance_m=sum(r["distance_m"] for r in work),
        recovery_s=sum(r["duration_s"] for r in intervals if r["role"] == "recovery"),
    )
    # One-second samples can overshoot short laps. Keep raw intervals intact.
    recorded = (description.get("recorded_workout") or {}).get("efforts", [])
    if category == "sprint" and recorded and len(recorded) == row["repetition_count"]:
        row["work_distance_m"] = sum(e["distance"] for e in recorded)
        row["work_s"] = sum(e["seconds"] for e in recorded)
    row["work_pace_s_per_km"] = (
        1000 * row["work_s"] / row["work_distance_m"]
        if row["work_distance_m"]
        else None
    )
    comparable = defaultdict(list)
    for r in work:
        if r.get("nominal_unit") is not None:
            comparable[(r["nominal_unit"], r["nominal_value"])].append(r["speed_mps"])
    group = max(comparable.values(), key=len, default=[])
    row["repetition_speed_cv"] = (
        pstdev(group) / (sum(group) / len(group)) if len(group) > 1 else None
    )
    return row


def export_fingerprint(tz):
    from .pipeline import code_hash
    from .progress_settings import SETTINGS
    from importlib.metadata import version

    return sha256(
        json.dumps(
            dict(
                code=code_hash("export"),
                timezone=tz,
                schemas=SCHEMAS,
                settings=asdict(SETTINGS),
                sdk=version("garmin-fit-sdk"),
                time_targets=TIME_TARGETS,
                distance_targets=DISTANCE_TARGETS,
            ),
            sort_keys=True,
        ).encode()
    ).hexdigest()


def export(root, tz=None, *, use_cache=True, notify=lambda **kw: None):
    root = Path(root).resolve()
    workspace = root / ".run"
    workspace.mkdir(exist_ok=True)
    from .config import load_config

    tz = tz or load_config(root).timezone
    descriptions = json.loads(
        (root / "descriptions/manifest.json").read_text(encoding="utf-8")
    )
    classified = json.loads(
        (root / "categorized/manifest.json").read_text(encoding="utf-8")
    )
    desc = {a["identity"]: a for a in descriptions["activities"]}
    cats = {a["source"]: a for a in classified["activities"]}
    paths = {
        p.relative_to(root / "uncategorized").as_posix(): p
        for p in sorted((root / "uncategorized").rglob("*.fit"))
    }
    if len({p.parent.name for p in paths.values()}) != len(paths):
        raise ValueError("Activity folder identifiers must be unique")
    if desc.keys() != paths.keys() or cats.keys() != paths.keys():
        raise ValueError("Refresh descriptions and classification before exporting.")
    output = root / "data"
    stage = workspace / "data-next"
    backup = workspace / "data-previous"
    from .progress_settings import SETTINGS

    export_key = export_fingerprint(tz)
    fingerprints = {
        path.parent.name: sha256(
            json.dumps(
                dict(description=desc[identity], classification=cats[identity]),
                sort_keys=True,
            ).encode()
        ).hexdigest()
        for identity, path in paths.items()
    }
    if (
        workspace.is_symlink()
        or workspace.is_junction()
        or not workspace.resolve().is_relative_to(root)
    ):
        raise ValueError("Unsafe workspace")
    if output.is_symlink() or output.is_junction():
        raise ValueError("Unsafe data directory")
    with publication_lock(workspace / "data.lock", timeout=60):
        if backup.exists():
            if output.exists():
                remove_tree(backup, workspace)
            else:
                rename_directory(backup, output)
        if stage.exists():
            remove_tree(stage, workspace)
        previous_weather = {}
        if (output / "sessions.csv").exists():
            with (output / "sessions.csv").open(encoding="utf-8", newline="") as stream:
                previous_weather = {
                    r["session_id"]: {field: r.get(field) for field in WEATHER_FIELDS}
                    for r in csv.DictReader(stream)
                }
        stage.mkdir()
        counts = {k: 0 for k in SCHEMAS}
        handles = {}
        writers = {}
        errors = []
        window_counts = Counter()
        per_session_counts = {}
        per_session_rows = {}
        score_sessions = []
        score_intervals = []
        score_bands = {}
        previous = {}
        readers = {}
        cached = ExitStack()
        try:
            if use_cache:
                try:
                    previous = json.loads(
                        (output / "manifest.json").read_text(encoding="utf-8")
                    )
                    if (
                        previous.get("export_key") != export_key
                        or previous.get("errors")
                        or any(
                            file_sha256((output / (name + ".csv")))
                            != previous["hashes"][name]
                            for name in SCHEMAS
                        )
                    ):
                        previous = {}
                except (OSError, ValueError, KeyError, TypeError):
                    previous = {}
            if previous:
                for name in SCHEMAS:
                    stream = cached.enter_context(
                        (output / (name + ".csv")).open(encoding="utf-8", newline="")
                    )
                    reader = csv.DictReader(stream)
                    if reader.fieldnames != list(SCHEMAS[name]):
                        raise ValueError("Invalid cached CSV schema")
                    readers[name] = iter(
                        groupby(reader, key=lambda row: row["session_id"])
                    )
            for name, fields in SCHEMAS.items():
                f = (stage / (name + ".csv")).open("w", encoding="utf-8", newline="")
                handles[name] = f
                writers[name] = csv.DictWriter(
                    f, fieldnames=fields, extrasaction="raise", lineterminator="\n"
                )
                writers[name].writeheader()

            def write(name, row):
                clean = {k: row.get(k) for k in SCHEMAS[name]}
                if name == "sessions":
                    clean.update(previous_weather.get(row["session_id"], {}))
                if any(isinstance(v, float) and not number(v) for v in clean.values()):
                    raise ValueError("Nonfinite CSV value")
                writers[name].writerow(clean)
                counts[name] += 1
                row_counts[name] += 1
                if name in ("sessions", "intervals"):
                    from .tables import TEXT

                    parsed = {}
                    for key, value in clean.items():
                        if value in (None, ""):
                            parsed[key] = None
                        else:
                            parsed[key] = value if key in TEXT else float(value)
                    destination = (
                        score_sessions if name == "sessions" else score_intervals
                    )
                    destination.append(parsed)

            notify(stage="Building analytical tables", completed=0, total=len(paths))
            for identity, path in paths.items():
                sid = path.parent.name
                row_counts = Counter()
                payload = path.read_bytes()
                if sha256(payload).hexdigest() != desc[identity]["sha256"]:
                    raise ValueError("FIT changed; refresh descriptions")
                if (
                    previous.get("session_fingerprints", {}).get(sid)
                    == fingerprints[sid]
                    and sid in previous.get("window_counts_by_session", {})
                    and sid in previous.get("row_counts_by_session", {})
                    and sid in previous.get("hr_score_bands", {})
                    and desc[identity]["status"] == "ok"
                ):
                    for name, reader in readers.items():
                        if not previous["row_counts_by_session"][sid].get(name):
                            continue
                        for old_sid, items in reader:
                            if old_sid == sid:
                                for row in items:
                                    write(name, row)
                                break
                        if (
                            row_counts[name]
                            != previous["row_counts_by_session"][sid][name]
                        ):
                            raise ValueError("Incomplete cached session")
                    per_session_counts[sid] = previous["window_counts_by_session"][sid]
                    per_session_rows[sid] = dict(row_counts)
                    score_bands[sid] = previous["hr_score_bands"][sid]
                    window_counts.update(per_session_counts[sid])
                    notify(
                        stage="Building analytical tables",
                        completed=counts["sessions"],
                        total=len(paths),
                    )
                    continue
                session_counts = Counter()
                try:
                    messages, decode_errors = Decoder(
                        Stream.from_byte_array(bytearray(payload))
                    ).read()
                    if decode_errors:
                        raise ValueError(str(decode_errors))
                    points, tracks, metadata = sample_rows(messages, sid)
                    observed_intervals = interval_rows(
                        sid, tracks, desc[identity], messages
                    )
                    intervals = (
                        interval_rows(
                            sid,
                            tracks,
                            desc[identity],
                            messages,
                            category=cats[identity]["category"],
                        )
                        if cats[identity]["category"] in CONTINUOUS_EASY_CATEGORIES
                        else observed_intervals
                    )
                    if (
                        abs(
                            sum(r["duration_s"] for r in intervals)
                            - sum(t.times[-1] - t.times[0] for t in tracks)
                        )
                        > 1e-5
                    ):
                        raise ValueError("Time conservation failed")
                    if (
                        abs(
                            sum(r["distance_m"] for r in intervals)
                            - sum(t.distance[-1] for t in tracks)
                        )
                        > 1e-3
                    ):
                        raise ValueError("Distance conservation failed")
                    session = session_row(
                        sid,
                        tracks,
                        metadata,
                        desc[identity],
                        cats[identity],
                        messages,
                        intervals,
                        tz,
                    )
                    rows = {
                        "samples": points,
                        "intervals": intervals,
                        "best_efforts": best_rows(sid, tracks),
                        "sessions": [session],
                    }
                    from .hr_windows import extract_windows
                    from .tables import TEXT

                    window_points = [
                        {
                            k: float(v) if k not in TEXT and v is not None else v
                            for k, v in p.items()
                        }
                        for p in points
                    ]
                    rows["hr_windows"] = list(
                        extract_windows(
                            sid,
                            session["date"],
                            window_points,
                            session_counts,
                            intervals=observed_intervals,
                        )
                    )
                    score_bands[sid] = session_bands(
                        session["category"],
                        intervals,
                        rows["hr_windows"],
                        (cats[identity].get("event") or {}).get("effort"),
                    )
                except (ValueError, KeyError, TypeError) as error:
                    errors.append({"session_id": sid, "error": str(error)})
                    rows = {
                        "sessions": [
                            dict(session_id=sid, status="error", error=str(error))
                        ]
                    }
                for name, items in rows.items():
                    for row in items:
                        write(name, row)
                per_session_counts[sid] = dict(session_counts)
                window_counts.update(session_counts)
                per_session_rows[sid] = dict(row_counts)
                notify(
                    stage="Building analytical tables",
                    completed=counts["sessions"],
                    total=len(paths),
                )
                if counts["sessions"] % 25 == 0:
                    print(f"Exported {counts['sessions']}/{len(paths)}", flush=True)
            cached.close()
            for name, f in handles.items():
                f.flush()
                os.fsync(f.fileno())
                f.close()
            hashes = {}
            notify(
                stage="Validating analytical tables", completed=0, total=len(SCHEMAS)
            )
            for name in SCHEMAS:
                hashes[name] = file_sha256((stage / (name + ".csv")))
                notify(
                    stage="Validating analytical tables",
                    completed=len(hashes),
                    total=len(SCHEMAS),
                )
            manifest = {
                "schema_version": SCHEMA_VERSION,
                "export_key": export_key,
                "session_fingerprints": fingerprints,
                "window_counts_by_session": per_session_counts,
                "row_counts_by_session": per_session_rows,
                "hr_score_bands": score_bands,
                "hr_score_version": SCORE_VERSION,
                **score_workouts(
                    score_sessions,
                    score_intervals,
                    score_bands,
                    {
                        identity.split("/", 1)[0]: dict(
                            distance_m=effort["distance"], duration_s=effort["seconds"]
                        )
                        for identity, row in cats.items()
                        if (effort := (row.get("event") or {}).get("effort"))
                    },
                ),
                "progress_settings": asdict(SETTINGS),
                "progress_fingerprint": SETTINGS.fingerprint(),
                "hr_window_counts": dict(window_counts),
                "timezone": tz,
                "counts": counts,
                "hashes": hashes,
                "errors": errors,
                "time_targets_s": TIME_TARGETS,
                "distance_targets_m": DISTANCE_TARGETS,
            }
            manifest["generation"] = dataset_generation(manifest)
            (stage / "manifest.json").write_text(
                json.dumps(manifest, sort_keys=True, indent=2) + "\n", encoding="utf-8"
            )
            if output.exists():
                if not (output / "manifest.json").exists():
                    raise ValueError("Unmanaged data directory")
                rename_directory(output, backup)
            rename_directory(stage, output)
            if backup.exists():
                remove_tree(backup, workspace)
            return manifest
        finally:
            cached.close()
            for f in handles.values():
                f.close()
