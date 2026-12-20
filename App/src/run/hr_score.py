"""Rank measured heart rate against historical sessions at comparable paces."""

import json
from bisect import bisect_right, insort
from collections import defaultdict
from hashlib import sha256
from itertools import groupby
from math import floor, sqrt
from statistics import median, quantiles

from .progress_model import nonoverlapping
from .easy_runs import CONTINUOUS_EASY_CATEGORIES, steady_windows

PACE_BAND_S = 15
MIN_REFERENCE_SECONDS = 60
MIN_REFERENCE_SESSIONS = 5
MAX_REFERENCE_WEIGHT = 2
MIN_SCORED_SECONDS = 180
MIN_COVERAGE = 0.70
RECORD_BONUS = 50
MIN_HEART_RATE_IQR = 3


def pace_band(duration_s, distance_m):
    pace = 1000 * duration_s / distance_m
    return str(PACE_BAND_S * floor((pace + PACE_BAND_S / 2) / PACE_BAND_S))


def session_bands(category, intervals, windows, event_effort=None):
    """Build one duration and median heart rate per pace band."""
    if category.startswith("easy/") or category == "long/steady":
        candidates = windows
    elif category.startswith("performance/") and event_effort:
        start, end = event_effort["start_s"], event_effort["end_s"]
        candidates = (w for w in windows if start <= w["start_s"] < w["end_s"] <= end)
    else:
        roles = {"work"}
        if category in {"performance/race", "other"} and all(
            row["role"] == "steady" for row in intervals
        ):
            roles = {"steady"}

        ranges = defaultdict(list)
        for row in intervals:
            if row["role"] in roles:
                ranges[row["chain_id"]].append((row["start_s"], row["end_s"]))
        starts = {}
        for chain, spans in ranges.items():
            spans.sort()
            starts[chain] = [start for start, _ in spans]

        def in_selected_passage(window):
            chain = window["chain_id"]
            index = bisect_right(starts.get(chain, ()), window["start_s"]) - 1
            return index >= 0 and window["end_s"] <= ranges[chain][index][1]

        candidates = filter(in_selected_passage, windows)

    selected = nonoverlapping(candidates, presorted=True)
    if category in CONTINUOUS_EASY_CATEGORIES:
        selected = steady_windows(selected)
    durations = defaultdict(float)
    heart_rates = defaultdict(list)
    for window in selected:
        seconds = window["duration_s"]
        band = pace_band(seconds, window["distance_m"])
        durations[band] += seconds
        heart_rates[band].append(window["avg_heart_rate_bpm"])
    return {band: [durations[band], median(hrs)] for band, hrs in heart_rates.items()}


def band_score(hr, reference):
    """Score against sorted (median heart rate, weight) pairs."""
    best, worst = reference[0][0], reference[-1][0]
    if hr < best:
        lower, _, upper = quantiles(
            (value for value, _ in reference), method="inclusive"
        )
        return 100 + RECORD_BONUS * (best - hr) / max(MIN_HEART_RATE_IQR, upper - lower)
    if hr > worst:
        return 0
    if best == worst:
        return 50
    if hr == worst:
        return 0
    if hr == best:
        return 100

    total = best_weight = worst_weight = rank = 0.0
    for value, weight in reference:
        total += weight
        if value == best:
            best_weight += weight
        if value == worst:
            worst_weight += weight
        if value > hr:
            rank += weight
        elif value == hr:
            rank += weight / 2
    return 100 * (rank - worst_weight / 2) / (total - (best_weight + worst_weight) / 2)


def session_score(
    bands, history, *, min_references=MIN_REFERENCE_SESSIONS, maximum=None
):
    eligible = sum(seconds for seconds, _ in bands.values())
    covered = 0
    weighted_score = 0
    for band, (seconds, hr) in bands.items():
        reference = history.get(band, ())
        if len(reference) >= min_references:
            covered += seconds
            value = band_score(hr, reference)
            if maximum is not None:
                value = min(maximum, value)
            weighted_score += seconds * value
    if covered < MIN_SCORED_SECONDS or covered < MIN_COVERAGE * eligible:
        return None
    score = floor(weighted_score / covered + 0.5)
    return min(maximum, score) if maximum is not None else score


def add_reference(history, bands):
    for band, (seconds, hr) in bands.items():
        if seconds >= MIN_REFERENCE_SECONDS:
            weight = min(MAX_REFERENCE_WEIGHT, sqrt(seconds / 60))
            insort(history[band], (hr, weight))


def score_history(dates, summaries):
    """Compare each session to the reference available before its date."""
    history = defaultdict(list)
    scores = {}
    ordered = sorted((day, sid) for sid, day in dates.items())
    for _, group in groupby(ordered, key=lambda item: item[0]):
        day_sessions = [sid for _, sid in group]
        for sid in day_sessions:
            scores[sid] = session_score(summaries[sid], history)
        for sid in day_sessions:
            add_reference(history, summaries[sid])
    return scores


def score_all_time(summaries):
    """Compare every session to the same reference built from the whole history."""
    history = defaultdict(list)
    for bands in summaries.values():
        add_reference(history, bands)
    return {
        sid: session_score(bands, history, maximum=100)
        for sid, bands in summaries.items()
    }


CONTEXT_TOLERANCE_SCALE = 2.0
CONTEXT_MAX_DURATION_RATIO = 3.0
CONTEXT_MIN_REFERENCE_SESSIONS = 3
MIN_EFFECTIVE_REFERENCES = 2.0
REPETITION_TOLERANCE_SCALE = 1.5
SCORE_VERSION = 13


def workout_formats(sessions, intervals, event_efforts=None):
    from .performance_score import effort_summary
    from .tables import number

    groups = defaultdict(list)
    for row in intervals:
        groups[row["session_id"]].append(row)
    formats = {}
    for session in sessions:
        sid = session["session_id"]
        summary = effort_summary(session, groups[sid], (event_efforts or {}).get(sid))
        if summary is None and session.get("status") == "ok":
            seconds = session.get("timer_s")
            # Activation and uncategorized continuous runs can still be references.
            if (
                not any(row["role"] == "work" for row in groups[sid])
                and number(seconds)
                and seconds > 0
            ):
                summary = dict(seconds=seconds, repetition=None, recovery=None)
        if summary is not None and summary["recovery"] == 0:
            summary = dict(summary, repetition=None, recovery=None)
        formats[sid] = summary
    return formats


def score_workouts(
    sessions,
    intervals,
    summaries,
    event_efforts=None,
    *,
    tolerance_scale=CONTEXT_TOLERANCE_SCALE,
):
    """Keep pace bands while weighting each reference by executed workout format."""
    from .performance_score import reference_weight

    formats = workout_formats(sessions, intervals, event_efforts)
    references = []
    for session in sessions:
        sid = session["session_id"]
        for band, (seconds, hr) in summaries.get(sid, {}).items():
            if seconds >= MIN_REFERENCE_SECONDS and formats[sid] is not None:
                base = min(MAX_REFERENCE_WEIGHT, sqrt(seconds / 60))
                references.append((sid, session["date"], band, hr, base))
    scores, progress = {}, {}
    for session in sessions:
        sid = session["session_id"]
        target = formats[sid]
        weights = {
            oid: reference_weight(
                target,
                other,
                tolerance_scale=tolerance_scale,
                repetition_tolerance_scale=REPETITION_TOLERANCE_SCALE,
                max_duration_ratio=CONTEXT_MAX_DURATION_RATIO,
            )
            for oid, other in formats.items()
            if target is not None and other is not None
        }
        history, earlier = defaultdict(list), defaultdict(list)
        for oid, day, band, hr, base in references:
            weight = base * weights.get(oid, 0)
            if weight > 0:
                history[band].append((hr, weight))
                if day < session["date"]:
                    earlier[band].append((hr, weight))

        def supported(rows):
            return {
                band: sorted(values)
                for band, values in rows.items()
                if len(values) >= CONTEXT_MIN_REFERENCE_SESSIONS
                and sum(w for _, w in values) ** 2 / sum(w * w for _, w in values)
                >= MIN_EFFECTIVE_REFERENCES
            }

        bands = summaries.get(sid, {})
        scores[sid] = session_score(
            bands,
            supported(history),
            min_references=CONTEXT_MIN_REFERENCE_SESSIONS,
            maximum=100,
        )
        progress[sid] = session_score(
            bands, supported(earlier), min_references=CONTEXT_MIN_REFERENCE_SESSIONS
        )
    return dict(hr_scores=scores, hr_progress_scores=progress)


def dataset_generation(manifest):
    content = {
        "hashes": manifest["hashes"],
        "progress": manifest["progress_fingerprint"],
    }
    for key in ("hr_scores", "hr_progress_scores"):
        if key in manifest:
            content[key] = manifest[key]
    return sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()
