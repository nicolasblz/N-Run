"""Calibrate elevation-adjusted distance squared over elapsed hours."""

from .tables import number
from math import floor
from statistics import quantiles

from .score_scale import MIN_REFERENCE_SESSIONS, score_series

EXCEPTIONAL_IQR_MULTIPLIER = 1.5


def effort_values(sessions):
    values = {}
    for session in sessions:
        distance = session.get("distance_m")
        ascent = session.get("ascent_m")
        seconds = session.get("elapsed_s")
        valid = (
            session.get("status") == "ok"
            and number(distance)
            and distance > 0
            and number(ascent)
            and ascent >= 0
            and number(seconds)
            and seconds > 0
        )
        effort_km = distance / 1000 + ascent / 100 if valid else None
        values[session["session_id"]] = (
            effort_km * effort_km / (seconds / 3600) if valid else None
        )
    return values


def fit_endurance_scale(values):
    valid = sorted(value for value in values if number(value) and value > 0)
    if len(valid) < MIN_REFERENCE_SESSIONS:
        return None
    lower, _, upper = quantiles(valid, n=4, method="inclusive")
    exceptional = upper + EXCEPTIONAL_IQR_MULTIPLIER * (upper - lower)
    return max(valid[-1], exceptional)


def apply_endurance_scale(value, scale, *, maximum=100):
    if scale is None or not number(value) or value <= 0:
        return None
    score = floor(100 * value / scale + 0.5)
    return min(maximum, score) if maximum is not None else score


def _scores(sessions):
    return score_series(
        effort_values(sessions),
        {session["session_id"]: session.get("date") for session in sessions},
        fit=fit_endurance_scale,
        evaluate=apply_endurance_scale,
    )


def score_sessions(sessions):
    return _scores(sessions)[0]


def progress_scores(sessions):
    return _scores(sessions)[1]
