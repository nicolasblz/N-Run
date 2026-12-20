"""Trailing measurements represent (elapsed - valid_duration, elapsed]."""

import csv
from bisect import bisect_right
from collections import Counter
from itertools import groupby
from math import ceil, sqrt

from .progress_settings import SETTINGS
from .tables import Track, TEXT, number
from .elevation import ElevationProfile


def recovery_exclusions(intervals, delay_s):
    intervals = list(intervals)
    ranges = [
        (i["start_s"], i["end_s"], "recovery")
        for i in intervals
        if i["role"] == "recovery" and i["end_s"] > i["start_s"]
    ]
    efforts = [
        i["end_s"]
        for i in intervals
        if i["role"] == "work" and i["end_s"] > i["start_s"]
    ]
    if efforts and delay_s:
        end = max(efforts)
        ranges.append((end, end + delay_s, "post_effort"))
    return sorted(ranges)


def exclusion_reason(start, end, ranges):
    for lo, hi, reason in ranges:
        if lo >= end:
            break
        if start < hi and end > lo:
            return reason
    return None


def continuous_tracks(points, settings=SETTINGS):
    group = []
    previous = None
    for p in points:
        dt = p["valid_duration_s"]
        valid = (
            dt
            and 0 < dt <= settings.max_gap_s
            and p["timer_active"]
            and p["chain_id"] is not None
            and number(p["distance_increment_m"])
            and p["distance_increment_m"] >= 0
        )
        adjacent = (
            previous is not None
            and p["chain_id"] == previous["chain_id"]
            and abs(p["elapsed_s"] - dt - previous["elapsed_s"]) < 1e-6
        )
        if group and (not valid or not adjacent):
            yield Track(group)
            group = []
        if valid:
            group.append(p)
        previous = p if valid else None
    if group:
        yield Track(group)


def extract_windows(
    sid, day, points, counts=None, settings=SETTINGS, *, overlapping=True, intervals=()
):
    counts = counts if counts is not None else Counter()
    exclusions = recovery_exclusions(intervals, settings.post_effort_delay_s)
    for track in continuous_tracks(points, settings):
        elevation = ElevationProfile(track, settings.altitude_smoothing_s)
        # Count each whole-second candidate after warmup, including insufficient contexts.
        start = (
            ceil(max(settings.warmup_s, track.times[0]) / settings.step_s)
            * settings.step_s
        )
        while start + settings.window_s <= track.times[-1]:
            end = start + settings.window_s
            context = start - settings.context_s
            counts["candidates"] += 1
            excluded = exclusion_reason(context, end, exclusions)
            if excluded:
                counts[excluded] += 1
                start += settings.step_s
                continue
            reason = None
            distance = track.area(track.distance, start, end)
            covered = track.area(track.coverage["heart_rate_bpm"], start, end)
            row = dict(
                start_s=start,
                end_s=end,
                duration_s=settings.window_s,
                distance_m=distance,
                speed_mps=distance / settings.window_s,
                pace_s_per_km=1000 * settings.window_s / distance
                if distance > 0
                else None,
                avg_heart_rate_bpm=track.area(
                    track.integrals["heart_rate_bpm"], start, end
                )
                / covered
                if covered
                else None,
                hr_coverage=covered / settings.window_s,
            )
            if context < track.times[0]:
                reason = "incomplete_context"
            elif row["hr_coverage"] < 1 - 1e-9:
                reason = "missing_hr"
            elif row["speed_mps"] < settings.min_speed_mps:
                reason = "low_speed"
            else:
                i = bisect_right(track.times, start)
                j = bisect_right(track.times, end)
                pts = track.points[i - 1 : j - 1 if end == track.times[j - 1] else j]
                hrs = [p["heart_rate_bpm"] for p in pts if number(p["heart_rate_bpm"])]
                lo, hi = min(hrs), max(hrs)
                if hi - lo > settings.max_hr_range_bpm:
                    reason = "changing_hr"
                else:
                    speeds = [
                        track.area(track.distance, t, t + settings.speed_bin_s)
                        / settings.speed_bin_s
                        for t in range(int(context), int(end), settings.speed_bin_s)
                    ]
                    mean_speed = sum(speeds) / len(speeds)
                    cv = (
                        sqrt(sum((v - mean_speed) ** 2 for v in speeds) / len(speeds))
                        / mean_speed
                    )
                    if cv > settings.max_speed_cv:
                        reason = "changing_speed"
                    else:
                        ascent, descent = elevation.totals(start, end)
                        ascent_ratio = ascent / distance if ascent is not None else None
                        descent_ratio = (
                            descent / distance if descent is not None else None
                        )
                        grade = (
                            (ascent - descent) / distance
                            if ascent is not None
                            else None
                        )
                        if ascent_ratio is not None and (
                            ascent_ratio > settings.max_ascent_ratio + 1e-12
                            or descent_ratio > settings.max_descent_ratio + 1e-12
                        ):
                            reason = "hilly"
                        else:
                            counts["accepted"] += 1
                            yield dict(
                                window_id=f"{sid}:h{start:g}",
                                session_id=sid,
                                date=day,
                                chain_id=track.points[0]["chain_id"],
                                **row,
                                context_start_s=context,
                                context_end_s=end,
                                min_heart_rate_bpm=lo,
                                max_heart_rate_bpm=hi,
                                hr_range_bpm=hi - lo,
                                speed_cv=cv,
                                grade=grade,
                                ascent_m=ascent,
                                descent_m=descent,
                                ascent_ratio=ascent_ratio,
                                descent_ratio=descent_ratio,
                            )
                            if not overlapping:
                                start = end
                                continue
            if reason:
                counts[reason] += 1
            start += settings.step_s


def iter_sample_windows(
    samples_path, sessions, settings=SETTINGS, *, intervals=(), counts=None
):
    dates = {s["session_id"]: s["date"] for s in sessions if s["status"] == "ok"}
    counts = counts if counts is not None else Counter()
    by_session = {}
    for interval in intervals:
        by_session.setdefault(interval["session_id"], []).append(interval)
    with samples_path.open(encoding="utf-8", newline="") as stream:
        rows = (
            {k: (v if k in TEXT else float(v)) if v else None for k, v in r.items()}
            for r in csv.DictReader(stream)
        )
        for sid, group in groupby(rows, key=lambda p: p["session_id"]):
            if sid in dates:
                yield from extract_windows(
                    sid,
                    dates[sid],
                    group,
                    counts,
                    settings,
                    intervals=by_session.get(sid, ()),
                )


def export_windows(samples_path, sessions, write, settings=SETTINGS, *, intervals=()):
    counts = Counter()
    for row in iter_sample_windows(
        samples_path, sessions, settings, intervals=intervals, counts=counts
    ):
        write("hr_windows", row)
    return dict(counts)
