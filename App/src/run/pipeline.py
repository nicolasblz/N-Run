from dataclasses import asdict
from hashlib import sha256
from importlib.metadata import version
import json

from .checksums import file_sha256
from .fitio import read_fit
from .models import Settings
from .segmentation import reconstruct
from .patterns import detect
from .labels import render
from .program import match_program
from .recorded import recorded_workout, workout_evidence


def describe(samples, settings=Settings(), program=None, *, recorded_laps=()):
    if not samples:
        raise ValueError("No usable running samples")
    blocks = reconstruct(samples, settings)
    pattern = detect(blocks, settings)
    association = match_program(pattern, program, settings)
    total_time = sum(s.seconds for s in samples)
    total_distance = sum(s.distance for s in samples)
    if (
        abs(sum(b.seconds for b in blocks) - total_time) > 1e-5
        or abs(sum(b.distance for b in blocks) - total_distance) > 1e-4
    ):
        raise ValueError(
            "Reconstruction does not conserve measured duration and distance"
        )
    measured_labels = render(blocks, pattern, settings)
    recorded = recorded_workout(recorded_laps, program, pattern, settings)
    dimensions = (
        association["dimensions"] if association["status"] == "matched" else None
    )
    session_totals = None
    if recorded_laps:
        lap_time = sum(lap["block"].seconds for lap in recorded_laps)
        if total_distance <= 0 or total_time < 0.98 * lap_time:
            session_totals = (
                lap_time,
                sum(lap["block"].distance for lap in recorded_laps),
            )
    labels = render(
        blocks,
        recorded or pattern,
        settings,
        recorded["dimensions"] if recorded else dimensions,
        session_totals=session_totals,
    )
    if labels["structure_label"] is None:
        raise ValueError("No usable running distance")
    return {
        **labels,
        "measured_structure_label": measured_labels["structure_label"],
        "label_source": "recorded_steps"
        if recorded
        else "matched_program"
        if dimensions
        else "signal",
        "session_summary_source": "lap_totals" if session_totals else "signal",
        "recorded_workout": workout_evidence(recorded) if recorded else None,
        "program_match": association,
        "shape": pattern["shape"],
        "measured_seconds": total_time,
        "measured_distance_m": total_distance,
        "blocks": [asdict(b) for b in blocks],
        "pattern": {
            **pattern,
            "efforts": [asdict(b) for b in pattern["efforts"]],
            "gaps": [asdict(b) if b else None for b in pattern["gaps"]],
        },
    }


def code_hash(stage="description"):
    from .fingerprints import source_hash

    return source_hash(stage)


def run(root, folders=(), settings=Settings(), *, notify=lambda **kw: None):
    before = code_hash()
    paths = sorted((root / "uncategorized").rglob("*.fit"))
    if folders:
        missing = set(folders) - {p.parent.name for p in paths}
        if missing:
            raise ValueError(f"Unknown activity folders: {sorted(missing)}")
        paths = [p for p in paths if p.parent.name in folders]
    if not paths:
        raise ValueError("No FIT files found")
    cached_path = root / "descriptions/manifest.json"
    cached = (
        json.loads(cached_path.read_text(encoding="utf-8"))
        if cached_path.exists()
        else {}
    )
    reusable = (
        {a["identity"]: a for a in cached.get("activities", [])}
        if cached.get("code_sha256") == before
        and cached.get("settings") == asdict(settings)
        else {}
    )
    results = []
    notify(completed=0, total=len(paths))
    for path in paths:
        identity = path.relative_to(root / "uncategorized").as_posix()
        original = file_sha256(path)
        if (
            identity in reusable
            and reusable[identity].get("sha256") == original
            and reusable[identity].get("status") == "ok"
        ):
            results.append(reusable[identity])
            notify(completed=len(results), total=len(paths))
            continue
        try:
            samples, metadata = read_fit(path, settings, include_laps=True)
            laps = metadata.pop("recorded_laps")
            result = {
                "identity": identity,
                "status": "ok",
                **metadata,
                **describe(samples, settings, metadata["program"], recorded_laps=laps),
            }
            timer = metadata["timer_seconds"]
            result["coverage"] = (
                result["measured_seconds"] / timer if timer and timer > 0 else None
            )
            result["quality_flags"] = (
                ["partial_measurement_coverage"]
                if result["coverage"] is None or result["coverage"] < 0.98
                else []
            )
        except (ValueError, RuntimeError) as error:
            result = {
                "identity": identity,
                "sha256": original,
                "status": "error",
                "error": str(error),
                "structure_label": None,
                "recovery_label": None,
            }
        if (
            result["sha256"] != original
            or file_sha256(path) != original
        ):
            raise RuntimeError(f"Source changed while processing: {identity}")
        results.append(result)
        notify(completed=len(results), total=len(paths))
    if code_hash() != before:
        raise RuntimeError(
            "Code changed during reconstruction; rerun with a stable version"
        )
    report = {
        "schema_version": 2,
        "algorithm_version": "3.3.0",
        "code_sha256": before,
        "settings": asdict(settings),
        "fit_sdk_version": version("garmin-fit-sdk"),
        "activities": results,
    }
    report["run_id"] = sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()
    return report
