"""Compare speed, work volume, repetition length and recovery across eligible workouts."""

from collections import defaultdict
from dataclasses import dataclass
from math import exp, log, isfinite
from statistics import median

from .tables import number
from .score_scale import score_series

MAX_DURATION_RATIO = 1.5
DURATION_TOLERANCE = log(1.5)
REPETITION_TOLERANCE = log(1.5)
RECOVERY_TOLERANCE = log(1.5)
MIN_REFERENCE_WEIGHT = 0.1
REFERENCE_WORK_SECONDS = 20 * 60


@dataclass(frozen=True)
class PerformanceParameters:
    work_duration_exponent: float = 0.07
    repetition_share_exponent: float = 0.02
    recovery_exponent: float = 0.06
    short_effort_exponent: float = 0.30
    short_effort_seconds: float = 120

    def __post_init__(self):
        values = (
            self.work_duration_exponent,
            self.repetition_share_exponent,
            self.recovery_exponent,
            self.short_effort_exponent,
            self.short_effort_seconds,
        )
        if any(not isfinite(value) or value < 0 for value in values):
            raise ValueError("Performance parameters must be finite and nonnegative.")
        if (
            self.short_effort_seconds <= 0
            or self.work_duration_exponent <= self.repetition_share_exponent
        ):
            raise ValueError(
                "Work duration must outweigh repetition share and the effort scale must be positive."
            )


PARAMETERS = PerformanceParameters()


def effort_summary(session, intervals, event=None):
    category = session.get("category") or "other"
    if session.get("status") != "ok" or category == "other":
        return None
    continuous = (
        category.startswith("easy/") and category != "easy/activation"
    ) or category == "long/steady"
    performance = category.startswith("performance/")
    work = [row for row in intervals if row["role"] == "work"]
    if event:
        seconds, distance = event["duration_s"], event["distance_m"]
    elif continuous or category == "performance/race":
        seconds, distance = session.get("timer_s"), session.get("distance_m")
    elif category == "sprint" and session.get("work_distance_m"):
        seconds, distance = session["work_s"], session["work_distance_m"]
    else:
        seconds = sum(row["duration_s"] for row in work)
        distance = sum(row["distance_m"] for row in work)
        if (
            not work
            and category == "threshold"
            and intervals
            and all(row["role"] == "steady" for row in intervals)
        ):
            seconds, distance = session.get("timer_s"), session.get("distance_m")
    if not all(number(value) and value > 0 for value in (seconds, distance)):
        return None
    repetition = recovery = None
    if not continuous and not performance:
        repetitions = defaultdict(float)
        for row in work:
            key = (row.get("series_index"), row.get("repetition_index"))
            if None in key:
                return None
            repetitions[key] += row["duration_s"]
        repetition = median(repetitions.values()) if repetitions else seconds
        recovery = (
            sum(row["duration_s"] for row in intervals if row["role"] == "recovery")
            / seconds
        )
    return dict(
        session_id=session["session_id"],
        date=session["date"],
        category="performance" if performance else category,
        distance_m=distance,
        seconds=seconds,
        speed=distance / seconds,
        repetition=repetition,
        recovery=recovery,
    )


def reference_weight(
    target,
    reference,
    *,
    tolerance_scale=1,
    repetition_tolerance_scale=None,
    max_duration_ratio=MAX_DURATION_RATIO,
):
    ratio = reference["seconds"] / target["seconds"]
    if ratio < 1 / max_duration_ratio or ratio > max_duration_ratio:
        return 0
    terms = [
        (
            log(reference["seconds"] / target["seconds"])
            / (DURATION_TOLERANCE * tolerance_scale)
        )
        ** 2
    ]
    for field, tolerance in (
        ("repetition", REPETITION_TOLERANCE),
        ("recovery", RECOVERY_TOLERANCE),
    ):
        left, right = target[field], reference[field]
        if (left is None) != (right is None):
            return 0
        if left is not None:
            scale = (
                repetition_tolerance_scale
                if field == "repetition" and repetition_tolerance_scale is not None
                else tolerance_scale
            )
            offset = 1 if field == "recovery" else 0
            terms.append(
                (log((right + offset) / (left + offset)) / (tolerance * scale)) ** 2
            )
    weight = exp(-sum(terms) / 2)
    return weight if weight >= MIN_REFERENCE_WEIGHT else 0


def performance_value(summary, parameters=PARAMETERS):
    if summary is None:
        return None
    seconds = summary["seconds"]
    repetition = summary["repetition"] or seconds
    recovery = summary["recovery"] or 0
    return (
        summary["speed"]
        * (seconds / REFERENCE_WORK_SECONDS) ** parameters.work_duration_exponent
        * (seconds / (seconds + parameters.short_effort_seconds))
        ** parameters.short_effort_exponent
        * (repetition / seconds) ** parameters.repetition_share_exponent
        * (1 + recovery) ** -parameters.recovery_exponent
    )


def performance_summary(session, intervals, event=None):
    # Keep the shared effort summary unchanged for HR comparisons and scatter plots.
    summary = effort_summary(session, intervals, event)
    if summary is None or summary["repetition"] is None:
        return summary
    work = [row for row in intervals if row["role"] == "work"]
    if not work:
        return dict(summary, repetition=None, recovery=None)
    repetitions = {(row["series_index"], row["repetition_index"]) for row in work}
    first = next(i for i, row in enumerate(intervals) if row["role"] == "work")
    last = max(i for i, row in enumerate(intervals) if row["role"] == "work")
    recovery = sum(
        row["duration_s"] for row in intervals[first:last] if row["role"] == "recovery"
    )
    return dict(
        summary,
        repetition=summary["seconds"] / len(repetitions),
        recovery=recovery / summary["seconds"],
    )


def score_sessions(sessions, intervals, event_efforts):
    groups = defaultdict(list)
    for row in intervals:
        groups[row["session_id"]].append(row)
    values, dates = {}, {}
    for session in sessions:
        sid = session["session_id"]
        category = session.get("category") or "other"
        dates[sid] = session.get("date")
        summary = (
            None
            if category.startswith("easy/")
            else performance_summary(session, groups[sid], event_efforts.get(sid))
        )
        values[sid] = performance_value(summary)
    scores, progress = score_series(values, dates)
    return dict(performance_scores=scores, performance_progress_scores=progress)
