"""Recognize endurance race pace from prior training and the event calendar."""

from dataclasses import dataclass
from datetime import date
from statistics import median

from .classification import LONG, SPEED, THRESHOLD, LONG_MINUTES, normalized
from .time_windows import REFERENCE_HISTORY_DAYS


@dataclass(frozen=True)
class PreparationSettings:
    event_horizon_days: int = 42
    reference_days: int = REFERENCE_HISTORY_DAYS
    buildup_days: int = 84
    pace_tolerance: float = 0.03
    minimum_days: int = 2
    minimum_work_m: float = 3000
    minimum_repetition_s: float = 240
    minimum_reference_minutes: float = 20
    minimum_reference_volume: float = 0.30
    minimum_consistent_work: float = 0.80


@dataclass(frozen=True)
class PreparationMatch:
    category: str
    event_date: str
    event_distance_km: float
    reference_pace: float
    work_pace: float
    references: tuple[str, ...]


def race_category(event):
    if event.type != "race" or "trail" in normalized(event.name):
        return None
    for distance, category in (
        (21.0975, "specific/half_marathon"),
        (42.195, "specific/marathon"),
    ):
        if abs(event.distance_km / distance - 1) <= 0.005:
            return category
    return None


def infer_preparation(
    session, sessions, events, easy_paces, excluded=(), settings=PreparationSettings()
):
    if (
        not session.work
        or session.work_minutes < 12
        or sum(b.distance_m for b in session.work) < settings.minimum_work_m
        or min(b.seconds for b in session.work) < settings.minimum_repetition_s
    ):
        return None
    matches = []
    for event in events:
        category = race_category(event)
        event_day = date.fromisoformat(event.date)
        if (
            not category
            or not 1 <= (event_day - session.day).days <= settings.event_horizon_days
        ):
            continue
        references = []
        for other in sessions:
            context = " ".join((other.title, other.program))
            easy = easy_paces.get(other.identity)
            if (
                other.identity in excluded
                or not other.work
                or not easy
                or not 1 <= (session.day - other.day).days <= settings.reference_days
                or not 1 <= (event_day - other.day).days <= settings.buildup_days
                or other.minutes < LONG_MINUTES
                or not LONG.search(context)
                or THRESHOLD.search(context)
                or SPEED.search(context)
                or other.work_minutes < settings.minimum_reference_minutes
                or other.work_minutes > 0.8 * other.minutes
                or sum(b.distance_m for b in other.work)
                < max(settings.minimum_work_m, event.distance_km * 100)
                or other.work_pace > 0.90 * easy
                or any(
                    abs(b.pace / other.work_pace - 1) > settings.pace_tolerance
                    for b in other.work
                )
                or abs(other.work_pace / session.work_pace - 1)
                > settings.pace_tolerance
            ):
                continue
            references.append(other)
        if len({r.day for r in references}) < settings.minimum_days:
            continue
        if (
            sum(b.distance_m for r in references for b in r.work)
            < event.distance_km * 1000 * settings.minimum_reference_volume
        ):
            continue
        target = median(r.work_pace for r in references)
        consistent = sum(
            b.distance_m
            for b in session.work
            if abs(b.pace / target - 1) <= settings.pace_tolerance
        )
        if consistent < settings.minimum_consistent_work * sum(
            b.distance_m for b in session.work
        ):
            continue
        matches.append(
            PreparationMatch(
                category,
                event.date,
                event.distance_km,
                target,
                session.work_pace,
                tuple(r.identity for r in references),
            )
        )
    # A nearby half and full marathon at the same training pace are ambiguous.
    if len({m.category for m in matches}) != 1:
        return None
    return min(matches, key=lambda m: m.event_date)
