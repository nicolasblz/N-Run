"""Use recorded lap boundaries when they identify executed workout steps."""

from dataclasses import asdict, replace
from datetime import datetime
from itertools import groupby
from math import isfinite
from statistics import median

from .models import Block
from .patterns import has_contrast, series_splits
from .labels import dimension
from .segmentation import combine


def extract_laps(messages):
    session = messages["session_mesgs"][0]
    origin = session["start_time"]
    laps = []
    for lap in messages.get("lap_mesgs", []):
        start = lap.get("start_time")
        seconds = lap.get("total_timer_time")
        distance = lap.get("total_distance")
        elapsed = lap.get("total_elapsed_time", seconds)
        if not isinstance(start, datetime) or not all(
            isinstance(value, (int, float)) and isfinite(value)
            for value in (seconds, distance, elapsed)
        ):
            return []
        if seconds <= 0 or distance < 0 or elapsed < seconds - 0.01:
            return []
        offset = (start - origin).total_seconds()
        block = Block(
            offset, offset + elapsed, distance, seconds, distance / seconds, 0
        )
        if offset < -1:
            return []
        if laps and offset < laps[-1]["block"].end:
            previous = laps[-1]["block"]
            if (
                offset < previous.start
                or offset < previous.start + previous.seconds - 2
            ):
                return []
            # Elapsed time can include a pause before this lap's recorded start.
            laps[-1]["block"] = replace(previous, end=offset)
        laps.append(
            {
                "index": lap.get("wkt_step_index"),
                "role": lap.get("intensity"),
                "block": block,
            }
        )
    for field, observed in (
        ("total_timer_time", sum(lap["block"].seconds for lap in laps)),
        ("total_distance", sum(lap["block"].distance for lap in laps)),
    ):
        total = session.get(field)
        if (
            not isinstance(total, (int, float))
            or total <= 0
            or abs(observed - total) > 0.02 * total
        ):
            return []
    return laps


def active_step(step, role, block):
    if not step or role != "active" or block.distance <= 0:
        return False
    if block.seconds >= 10:
        return True
    if step.get("duration_type") == "distance":
        target = step.get("duration_distance")
        return (
            isinstance(target, (int, float))
            and 30 <= target <= 120
            and abs(block.distance - target) <= max(2, target * 0.05)
            and block.seconds >= 3
        )
    target = step.get("duration_time")
    return (
        step.get("duration_type") == "time"
        and isinstance(target, (int, float))
        and 0 < target <= 10
        and abs(block.seconds - target) <= 1
    )


def recorded_workout(laps, program, measured, settings):
    if not laps or not program:
        return None
    steps = {
        step["message_index"]: step
        for step in program.get("steps", [])
        if "message_index" in step
    }
    groups = []
    for (index, role), chunk in groupby(
        laps, key=lambda lap: (lap["index"], lap["role"])
    ):
        step = steps.get(index)
        if index is not None and (step is None or step.get("intensity") != role):
            return None
        groups.append((step, role, combine([lap["block"] for lap in chunk])))

    active = [
        i
        for i, (step, role, block) in enumerate(groups)
        if active_step(step, role, block)
    ]
    if not active:
        return None
    # Some workouts mark their introductory jog as active before a repeated step.
    if len(active) >= 4 and active[1] == active[0] + 1:
        first, repeated = (groups[i][2] for i in active[:2])
        rests = [
            block.speed
            for _, role, block in groups[active[1] :]
            if role in ("recovery", "rest")
        ]
        if (
            rests
            and groups[active[0]][0] != groups[active[1]][0]
            and all(groups[i][0] == groups[active[1]][0] for i in active[1:])
            and first.seconds >= 2 * repeated.seconds
            and not has_contrast(first.speed, median(rests), settings)
            and has_contrast(repeated.speed, first.speed, settings)
        ):
            active.pop(0)
    efforts = [groups[i][2] for i in active]
    # An abandoned workout can be followed by a different, untagged interval session.
    for step, role, block in groups[active[-1] + 1 :]:
        if (
            step is None
            and role in ("active", "interval")
            and any(
                effort.start >= block.start - settings.bin_seconds
                and min(effort.end, block.end) - max(effort.start, block.start) >= 90
                for effort in measured["efforts"]
            )
        ):
            return None

    gaps = []
    for left, right in zip(active, active[1:]):
        between = groups[left + 1 : right]
        if between and all(role in ("recovery", "rest") for _, role, _ in between):
            gaps.append(combine([block for _, _, block in between]))
        else:
            gaps.append(None)
    if not any(gap is not None for gap in gaps):
        if len(active) == 1:
            before, after = groups[: active[0]], groups[active[0] + 1 :]
            if not before or not after:
                return None
            warmup = combine([block for _, _, block in before])
            cooldown = combine([block for _, _, block in after])
            if not has_contrast(
                efforts[0].speed, max(warmup.speed, cooldown.speed), settings
            ):
                return None
        elif not any(
            has_contrast(middle.speed, max(left.speed, right.speed), settings)
            for left, middle, right in zip(efforts, efforts[1:], efforts[2:])
        ):
            return None

    dimensions = []
    for index, effort in zip(active, efforts):
        step = groups[index][0]
        unit = step.get("duration_type")
        if unit not in ("distance", "time"):
            unit = "time"
        value = effort.seconds if unit == "time" else effort.distance
        nominal = step.get("duration_time" if unit == "time" else "duration_distance")
        if (
            isinstance(nominal, (float, int))
            and nominal > 0
            and abs(value - nominal) <= max(1, nominal * 0.03)
        ):
            value = nominal
        dimensions.append((unit, round(value)))
    recovery_dimensions = []
    for left, right, gap in zip(active, active[1:], gaps):
        between = groups[left + 1 : right]
        units = {step.get("duration_type") for step, _, _ in between if step}
        unit = next(iter(units)) if len(units) == 1 else None
        recovery_dimensions.append(
            (unit, round(gap.distance if unit == "distance" else gap.seconds))
            if gap and unit in ("time", "distance")
            else None
        )
    if (
        len(efforts) >= 3
        and not any(gaps)
        and sum(block.seconds for block in efforts) >= 70 * 60
    ):
        # Some Garmin workouts mark every step active, including floating recovery.
        fast = [
            i
            for i in range(1, len(efforts) - 1)
            if has_contrast(
                efforts[i].speed,
                max(efforts[i - 1].speed, efforts[i + 1].speed),
                settings,
            )
        ]
        if fast:
            floating = [combine(efforts[a + 1 : b]) for a, b in zip(fast, fast[1:])]
            recovery_dimensions = []
            for a, b, gap in zip(fast, fast[1:], floating):
                units = {dim[0] for dim in dimensions[a + 1 : b]}
                unit = next(iter(units)) if len(units) == 1 else None
                recovery_dimensions.append(
                    (unit, round(gap.distance if unit == "distance" else gap.seconds))
                    if unit
                    else None
                )
            efforts = [efforts[i] for i in fast]
            dimensions = [dimensions[i] for i in fast]
            gaps = floating
    if len(efforts) == 1 and len(measured["efforts"]) == 1:
        original, observed = efforts[0], measured["efforts"][0]
        overlap = min(original.end, observed.end) - max(original.start, observed.start)
        if (
            overlap >= 0.90 * original.seconds
            and abs(observed.start - original.start) <= settings.effort_pause_seconds
            and observed.end - original.end >= max(60, 0.10 * original.seconds)
            and observed.seconds <= 1.30 * original.seconds
            and abs(observed.speed / original.speed - 1)
            <= settings.program_relative_tolerance
        ):
            # A clearly measured continuation can supersede the planned finish.
            inferred = dimension([observed], settings)
            if inferred and inferred[0] == dimensions[0][0]:
                efforts = [observed]
                dimensions = [inferred]
    return {
        "efforts": efforts,
        "gaps": gaps,
        "series_splits": series_splits(gaps),
        "dimensions": dimensions,
        "recovery_dimensions": recovery_dimensions,
    }


def workout_evidence(workout):
    return {
        **workout,
        "efforts": [asdict(block) for block in workout["efforts"]],
        "gaps": [asdict(block) if block else None for block in workout["gaps"]],
    }
