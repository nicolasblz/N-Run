"""Conservative race-pace inference from prior performances and executed repetitions."""

from dataclasses import dataclass
from datetime import date
from math import isfinite
from statistics import median

from .classification import RACE, TEST


@dataclass(frozen=True)
class SpecificSettings:
    history_days: int = 90
    endurance_exponent: float = 1.06
    faster_tolerance: float = 0.08
    slower_tolerance: float = 0.02
    ambiguity_margin: float = 0.01
    minimum_consistent_work: float = 0.8
    maximum_pace_spread: float = 0.08
    short_repetition_s: float = 210
    short_repetition_faster_tolerance: float = 0.03


@dataclass(frozen=True)
class Performance:
    identity: str
    day: date
    distance_m: float
    seconds: float


@dataclass(frozen=True)
class SpecificMatch:
    category: str
    reference_identity: str
    reference_date: str
    reference_pace: float
    work_pace: float
    hour_pace: float


def performance_history(sessions, race_identities=(), event_matches=None):
    event_matches = event_matches or {}
    performances = []
    for session in sessions:
        if not (
            session.identity in event_matches
            or session.identity in race_identities
            or TEST.search(session.title)
            or RACE.search(session.title)
        ):
            continue
        if "trail" in session.title:
            continue
        if session.identity in event_matches:
            effort = event_matches[session.identity]["effort"]
            distance, seconds = effort["distance"], effort["seconds"]
        elif TEST.search(session.title) and len(session.work) == 1:
            distance, seconds = session.work[0].distance_m, session.work[0].seconds
        elif not session.work:
            distance, seconds = session.km * 1000, session.minutes * 60
        else:
            continue  # Never use an average that includes recoveries or warm-up.
        if (
            all(isfinite(v) and v > 0 for v in (distance, seconds))
            and 3000 <= distance <= 12000
        ):
            performances.append(
                Performance(session.identity, session.day, distance, seconds)
            )
    return performances


def infer_specific(session, performances, settings=SpecificSettings()):
    history = [
        p
        for p in performances
        if p.identity != session.identity
        and 0 < (session.day - p.day).days <= settings.history_days
    ]
    work = session.work
    if not history or len(work) < 2 or len(session.recoveries) != len(work) - 1:
        return None
    if any(
        not all(isfinite(v) and v > 0 for v in (b.seconds, b.distance_m)) for b in work
    ):
        return None
    if any(not isfinite(v) or v <= 0 for v in session.recoveries):
        return None
    total_distance = sum(b.distance_m for b in work)
    typical_pace = median(b.pace for b in work)
    consistent = [
        b
        for b in work
        if abs(b.pace / typical_pace - 1) <= settings.maximum_pace_spread
    ]
    if (
        sum(b.distance_m for b in consistent)
        < settings.minimum_consistent_work * total_distance
    ):
        return None
    exponent = settings.endurance_exponent
    # A recent demonstrated capacity; never use a future race to relabel its preparation.
    reference = min(
        history,
        key=lambda p: (
            p.seconds * (5000 / p.distance_m) ** exponent,
            -p.day.toordinal(),
        ),
    )
    hour_distance = reference.distance_m * (3600 / reference.seconds) ** (1 / exponent)
    hour_pace = 3600 * 1000 / hour_distance
    candidates = []
    for (
        distance,
        category,
        minimum_work,
        maximum_work,
        shortest,
        longest,
        rest_ratio,
    ) in (
        (5000, "specific/5k", 3000, 5500, 750, 1600, 0.8),
        (10000, "specific/10k", 5000, 11000, 950, 3200, 0.6),
    ):
        if (
            distance == 10000
            and session.work_unit == "time"
            and median(b.seconds for b in work) >= 240
            and session.work_minutes >= 12
        ):
            continue  # Long time-based repetitions favor threshold over inferred 10 km specificity.
        if not minimum_work <= total_distance <= maximum_work:
            continue
        qualifying = sum(
            b.distance_m
            for b in work
            if shortest <= b.distance_m <= longest and b.seconds >= 120
        )
        if qualifying < settings.minimum_consistent_work * total_distance:
            continue
        if median(session.recoveries) > rest_ratio * median(b.seconds for b in work):
            continue
        target = (
            reference.seconds
            * (distance / reference.distance_m) ** exponent
            * 1000
            / distance
        )
        relative = session.work_pace / target - 1
        if not -settings.faster_tolerance <= relative <= settings.slower_tolerance:
            continue
        if (
            distance == 5000
            and median(b.seconds for b in work) <= settings.short_repetition_s
            and relative < -settings.short_repetition_faster_tolerance
        ):
            continue  # Short work clearly faster than 5 km pace belongs to the speed rules.
        error = abs(relative)
        # One-hour pace is only a conservative tempo proxy, not a physiological threshold estimate.
        if abs(session.work_pace / hour_pace - 1) - error < settings.ambiguity_margin:
            continue
        candidates.append(
            (
                error,
                SpecificMatch(
                    category,
                    reference.identity,
                    reference.day.isoformat(),
                    target,
                    session.work_pace,
                    hour_pace,
                ),
            )
        )
    candidates.sort(key=lambda item: item[0])
    if not candidates or (
        len(candidates) > 1
        and candidates[1][0] - candidates[0][0] < settings.ambiguity_margin
    ):
        return None
    return candidates[0][1]
