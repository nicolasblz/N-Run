"""Calibrate positive effort values against all-time and strictly earlier history."""

from collections import defaultdict
from itertools import groupby
from math import asinh, floor, log
from statistics import median, quantiles

from .tables import number

MIN_REFERENCE_SESSIONS = 3
MIN_LOG_SPREAD = log(1.03)
MEDIAN_SCORE = 40
UPPER_DECILE_SCORE = 80


def fit_scale(values):
    logged = sorted(log(value) for value in values if number(value) and value > 0)
    if len(logged) < MIN_REFERENCE_SESSIONS:
        return None
    center = median(logged)
    upper = quantiles(logged, n=10, method="inclusive")[8]
    return center, max(upper - center, MIN_LOG_SPREAD)


def apply_scale(value, scale, *, maximum=100):
    if scale is None or not number(value) or value <= 0:
        return None
    center, spread = scale
    relative_value = (log(value) - center) / spread
    score = MEDIAN_SCORE + (UPPER_DECILE_SCORE - MEDIAN_SCORE) * asinh(
        relative_value
    ) / asinh(1)
    score = max(0, floor(score + 0.5))
    return min(maximum, score) if maximum is not None else score


def score_series(values, dates, cohorts=None, *, fit=fit_scale, evaluate=apply_scale):
    cohorts = cohorts or {}
    groups = defaultdict(list)
    for sid, value in values.items():
        if number(value) and value > 0:
            groups[cohorts.get(sid)].append(sid)
    scores = dict.fromkeys(values)
    progress = dict.fromkeys(values)
    for members in groups.values():
        scale = fit(values[sid] for sid in members)
        for sid in members:
            scores[sid] = evaluate(values[sid], scale)
        history = []
        ordered = sorted((dates[sid], sid) for sid in members if dates.get(sid))
        for _, group in groupby(ordered, key=lambda item: item[0]):
            day = [sid for _, sid in group]
            scale = fit(history)
            for sid in day:
                progress[sid] = evaluate(values[sid], scale, maximum=None)
            history.extend(values[sid] for sid in day)
    return scores, progress
