"""Within-session cardiac decoupling using already eligible HR windows."""

from dataclasses import dataclass
from math import exp, log
from statistics import median

from .progress_settings import SETTINGS
from .tables import number


@dataclass(frozen=True)
class DriftSettings:
    speed_tolerance: float = 0.02
    minimum_matched_s: int = 60
    long_repetition_s: int = 180
    settling_s: int = 60
    duration_tolerance: float = 0.30
    position_tolerance_s: int = 20


DEFAULTS = DriftSettings()


def compatibility(first, last, settings):
    if abs(log(last["speed_mps"] / first["speed_mps"])) > log(
        1 + settings.speed_tolerance
    ):
        return 0
    a, b = first.get("repetition"), last.get("repetition")
    if a is None or b is None:
        return 1 if a is b else 0
    ratio = max(a["duration_s"], b["duration_s"]) / min(
        a["duration_s"], b["duration_s"]
    )
    position = abs(a["offset_s"] - b["offset_s"])
    if (
        ratio > 1 + settings.duration_tolerance
        or position > settings.position_tolerance_s
    ):
        return 0
    # Recovery and series position reduce weight smoothly, without extra exclusions.
    recovery = (1 + min(a["recovery_s"], b["recovery_s"])) / (
        1 + max(a["recovery_s"], b["recovery_s"])
    )
    return recovery**0.25 / (1 + 0.1 * abs(a["series_position"] - b["series_position"]))


def matched_drift(early, late, settings=DEFAULTS):
    available = list(late)
    pairs = []
    for first in sorted(early, key=lambda w: w["speed_mps"]):
        candidates = [
            (
                abs(log(last["speed_mps"] / first["speed_mps"])) - 0.01 * weight,
                index,
                weight,
            )
            for index, last in enumerate(available)
            if (weight := compatibility(first, last, settings)) > 0
        ]
        if not candidates:
            continue
        _, index, quality = min(candidates)
        last = available.pop(index)
        duration = min(first["duration_s"], last["duration_s"])
        change = log(
            (last["speed_mps"] / last["avg_heart_rate_bpm"])
            / (first["speed_mps"] / first["avg_heart_rate_bpm"])
        )
        pairs.append((change, duration, duration * quality))
    duration = sum(seconds for _, seconds, _ in pairs)
    if duration < settings.minimum_matched_s:
        return None
    center = median(value for value, _, _ in pairs)
    deviation = median(abs(value - center) for value, _, _ in pairs)
    radius = max(3 * 1.4826 * deviation, 0.01)
    total_weight = sum(weight for _, _, weight in pairs)
    change = (
        sum(
            max(center - radius, min(center + radius, value)) * weight
            for value, _, weight in pairs
        )
        / total_weight
    )
    return dict(percent=100 * (1 - exp(change)), matched_duration_s=duration)


def calculate(session, windows, points, intervals, settings=DEFAULTS):
    if session.get("status") != "ok":
        return None
    continuous = session.get("category", "") in {
        "easy/easy_run",
        "easy/base",
        "easy/warm_up",
        "long/steady",
    }
    work = sorted(
        (
            row
            for row in intervals
            if row["role"] == "work" and row["end_s"] > row["start_s"]
        ),
        key=lambda row: row["start_s"],
    )
    single_effort = work[0] if not continuous and len(work) == 1 else None
    if not continuous and not work:
        steady = [
            row
            for row in intervals
            if row["role"] == "steady" and row["end_s"] > row["start_s"]
        ]
        if len(steady) == 1 and (
            session.get("category", "").startswith("performance/")
            or all(row["role"] == "steady" for row in intervals)
        ):
            single_effort = steady[0]
        else:
            return None
    continuous = continuous or single_effort is not None
    start = SETTINGS.warmup_s
    end = max((p["elapsed_s"] for p in points if p.get("timer_active")), default=0)
    if single_effort is not None:
        settling = settings.settling_s if single_effort["role"] == "work" else 0
        start = max(start, single_effort["start_s"] + settling)
        end = min(end, single_effort["end_s"])
    blocks = []
    positions = {}
    previous_end = None
    for block in work:
        series = block.get("series_index") or 0
        position = positions.get(series, 0)
        positions[series] = position + 1
        duration = block["end_s"] - block["start_s"]
        recovery = (
            sum(
                max(
                    0,
                    min(r["end_s"], block["start_s"]) - max(r["start_s"], previous_end),
                )
                for r in intervals
                if r["role"] == "recovery"
            )
            if previous_end is not None
            else 0
        )
        blocks.append(
            dict(
                block,
                duration_s=duration,
                series_position=position,
                recovery_s=recovery,
            )
        )
        previous_end = block["end_s"]
    eligible = []
    for window in sorted(windows, key=lambda w: w["start_s"]):
        lo, hi = window["start_s"], window["end_s"]
        if lo < start or hi > end:
            continue
        if single_effort is not None and window.get("chain_id") != single_effort.get(
            "chain_id"
        ):
            continue
        if not all(
            number(window.get(key)) and window[key] > 0
            for key in ("speed_mps", "avg_heart_rate_bpm", "duration_s")
        ):
            continue
        repetition = None
        if not continuous:
            block = next(
                (
                    b
                    for b in blocks
                    if b["start_s"] <= lo
                    and hi <= b["end_s"]
                    and b.get("chain_id") == window.get("chain_id")
                ),
                None,
            )
            if block is None:
                continue
            offset = lo - block["start_s"]
            if block["duration_s"] >= settings.long_repetition_s:
                if offset < settings.settling_s:
                    continue
            elif block["series_position"] == 0:
                continue
            repetition = dict(
                duration_s=block["duration_s"],
                offset_s=offset,
                recovery_s=block["recovery_s"],
                series_position=block["series_position"],
            )
        eligible.append(dict(window, repetition=repetition))
    total = sum(window["duration_s"] for window in eligible)
    if total <= 0:
        return None
    halves = ([], [])
    elapsed = 0
    for window in eligible:
        finish = elapsed + window["duration_s"]
        # Keep whole HR windows. Omit a window straddling the filtered midpoint.
        if not elapsed < total / 2 < finish:
            halves[finish > total / 2].append(window)
        elapsed = finish
    result = matched_drift(*halves, settings)
    if result is None:
        return None
    reference_duration = max(0, end - start) if continuous else 0
    if not continuous:
        for block in blocks:
            if block["duration_s"] < settings.long_repetition_s:
                if block["series_position"] == 0:
                    continue
                block_start = block["start_s"]
            else:
                block_start = block["start_s"] + settings.settling_s
            reference_duration += max(
                0, min(end, block["end_s"]) - max(start, block_start)
            )
    session_coverage = (
        2 * result["matched_duration_s"] / reference_duration
        if reference_duration > 0
        else None
    )
    return dict(
        result,
        session_coverage=session_coverage,
        reference_duration_s=reference_duration,
        coverage=2 * result["matched_duration_s"] / total,
        warmup_s=SETTINGS.warmup_s,
    )
