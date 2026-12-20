"""Match structured workout steps after independent signal reconstruction."""

from math import isfinite

from .models import Settings


def extract_program(messages):
    keys = (
        "message_index",
        "duration_type",
        "duration_time",
        "duration_distance",
        "duration_step",
        "repeat_steps",
        "intensity",
    )
    steps = [
        {key: s[key] for key in keys if key in s}
        for s in messages.get("workout_step_mesgs", [])
    ]
    names = []
    for workout in messages.get("workout_mesgs", []):
        name = workout.get("wkt_name")
        if isinstance(name, (list, tuple)):
            name = name[0] if name else None
        if isinstance(name, str) and name.strip():
            names.append(name)
    return {"steps": steps, "names": names}


def expand(program, limit=2048):
    steps = program.get("steps", [])
    if not steps:
        return []
    ids = [s.get("message_index") for s in steps]
    if any(not isinstance(i, int) for i in ids) or len(set(ids)) != len(ids):
        raise ValueError("Invalid workout step indexes")
    steps = sorted(steps, key=lambda s: s["message_index"])
    positions = {s["message_index"]: i for i, s in enumerate(steps)}
    output, repeats, cursor, operations = [], {}, 0, 0
    while cursor < len(steps):
        operations += 1
        if operations > limit or len(output) >= limit:
            raise ValueError("Workout expansion limit exceeded")
        step = steps[cursor]
        kind = step.get("duration_type")
        if kind == "repeat_until_steps_cmplt":
            start = positions.get(step.get("duration_step"))
            count = step.get("repeat_steps")
            if (
                start is None
                or start >= cursor
                or not isinstance(count, int)
                or not 1 <= count <= limit
            ):
                raise ValueError("Invalid workout repeat")
            done = repeats.get(cursor, 1)
            if done < count:
                repeats[cursor] = done + 1
                for inner in list(repeats):
                    if start <= inner < cursor:
                        del repeats[inner]
                cursor = start
                continue
        elif kind in ("time", "distance", "open"):
            value = step.get("duration_time" if kind == "time" else "duration_distance")
            if kind != "open" and (
                not isinstance(value, (float, int)) or not isfinite(value) or value <= 0
            ):
                raise ValueError("Invalid workout duration")
            output.append(
                {
                    "step_index": step["message_index"],
                    "role": step.get("intensity"),
                    "unit": kind,
                    "value": value if kind != "open" else None,
                }
            )
        else:
            raise ValueError("Unsupported workout duration or conditional repeat")
        cursor += 1
    return output


def compatible(block, unit, value, settings):
    measured = block.seconds if unit == "time" else block.distance
    boundary_error = 2 * settings.bin_seconds * (1 if unit == "time" else block.speed)
    tolerance = settings.program_relative_tolerance * value + boundary_error
    return abs(measured - value) <= tolerance


def recovery_dimension(steps):
    if not steps or any(s["role"] not in ("recovery", "rest") for s in steps):
        return None
    units = {s["unit"] for s in steps}
    if len(units) != 1 or "open" in units:
        return None
    return steps[0]["unit"], sum(s["value"] for s in steps)


def match_program(pattern, program, settings=Settings()):
    result = {
        "status": "unavailable",
        "dimensions": None,
        "planned_efforts": None,
        "observed_efforts": len(pattern["efforts"]),
        "matching_offsets": [],
        "checked_recoveries": 0,
    }
    if not program or not program.get("steps"):
        return result
    try:
        sequence = expand(program)
    except ValueError as error:
        return {**result, "status": "unsupported", "reason": str(error)}
    active = [i for i, s in enumerate(sequence) if s["role"] == "active"]
    result["planned_efforts"] = len(active)
    work = pattern["efforts"]
    if not work:
        return {**result, "status": "no_observed_efforts"}
    if not active or len(work) > len(active):
        return {**result, "status": "mismatch"}
    candidates = []
    # Only contiguous portions are allowed: never cherry-pick unrelated planned steps.
    for offset in range(len(active) - len(work) + 1):
        chosen = active[offset : offset + len(work)]
        planned = [sequence[i] for i in chosen]
        if any(
            s["unit"] not in ("time", "distance")
            or not compatible(b, s["unit"], s["value"], settings)
            for b, s in zip(work, planned)
        ):
            continue
        checked, conflicts, shortened = 0, 0, 0
        for j, gap in enumerate(pattern["gaps"]):
            if gap is None:
                continue
            recovery_steps = sequence[chosen[j] + 1 : chosen[j + 1]]
            dim = recovery_dimension(recovery_steps)
            if dim is None:
                conflicts += 1
                continue
            checked += 1
            if not compatible(gap, *dim, settings):
                # Adjacent short/series rests may execute only the longer rest.
                longest = max(s["value"] for s in recovery_steps)
                if len(recovery_steps) > 1 and compatible(
                    gap, dim[0], longest, settings
                ):
                    shortened += 1
                else:
                    conflicts += 1
        if conflicts or (len(work) > 1 and checked == 0):
            continue
        dimensions = [(s["unit"], s["value"]) for s in planned]
        candidates.append((offset, dimensions, checked, shortened))
    if not candidates:
        return {**result, "status": "mismatch"}
    signatures = {tuple(c[1]) for c in candidates}
    if len(signatures) != 1:
        return {
            **result,
            "status": "ambiguous",
            "matching_offsets": [c[0] for c in candidates],
        }
    return {
        **result,
        "status": "matched",
        "dimensions": candidates[0][1],
        "matching_offsets": [c[0] for c in candidates],
        "checked_recoveries": candidates[0][2],
        "shortened_recoveries": candidates[0][3],
    }
