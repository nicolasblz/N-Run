"""Chronological evaluation on entirely held-out days; prints results only."""

from collections import defaultdict, Counter
from datetime import date, timedelta
import json
from pathlib import Path
from statistics import mean, median
from dataclasses import replace

from .tables import iter_table, load_table
from .progress_model import (
    nonoverlapping,
    fit_day,
    pace_at,
    hr_at,
)
from .progress_settings import SETTINGS
from .hr_windows import recovery_exclusions, exclusion_reason, iter_sample_windows


def compare_variants(variants, sessions, reference_windows, settings=SETTINGS):
    """Previous-day training and identical scoring passages, balanced per session."""
    reference = defaultdict(list)
    for w in reference_windows:
        reference[w["date"]].append(w)
    errors = {k: defaultdict(list) for k in variants}
    eligible = Counter()
    for index, (day, test) in enumerate(sorted(reference.items())):
        before = date.fromisoformat(day) - timedelta(days=1)
        fits = {
            k: fit_day(rows, before, settings, sessions=sessions)
            for k, rows in variants.items()
        }
        valid = {k: f["model"] is not None for k, f in fits.items()}
        for w in test:
            for k, ok in valid.items():
                eligible[k] += ok
            if not all(valid.values()):
                continue
            for k, f in fits.items():
                errors[k][w["session_id"]].append(
                    (
                        pace_at(f["model"], w["avg_heart_rate_bpm"])
                        - w["pace_s_per_km"],
                        hr_at(f["model"], w["pace_s_per_km"]) - w["avg_heart_rate_bpm"],
                    )
                )
        if (index + 1) % 50 == 0:
            print(f"Validated {index + 1}/{len(reference)} days", flush=True)
    total_minutes = sum(s["measured_s"] for s in sessions if s["status"] == "ok") / 60
    result = {}
    latest = max(reference, default=None)
    for k, rows in variants.items():
        groups = errors[k]
        f = fit_day(rows, latest, settings, sessions=sessions) if latest else None
        result[str(k)] = dict(
            usable_minutes=sum(w["duration_s"] for w in rows) / 60,
            total_minutes=total_minutes,
            windows=len(rows),
            validation_sessions=len(groups),
            common_test_windows=sum(map(len, groups.values())),
            eligible_test_windows=eligible[k],
            mae_pace=mean(mean(abs(e[0]) for e in es) for es in groups.values())
            if groups
            else None,
            mae_bpm=mean(mean(abs(e[1]) for e in es) for es in groups.values())
            if groups
            else None,
            bias_bpm=mean(mean(e[1] for e in es) for es in groups.values())
            if groups
            else None,
            latest_paces={
                str(hr): pace_at(f["model"], hr)
                if f and f["model"] is not None
                else None
                for hr in settings.targets_bpm
            },
        )
    return result


def evaluate_context_thresholds(directory, settings=SETTINGS):
    sessions = load_table(directory, "sessions")
    intervals = load_table(directory, "intervals")
    previous = replace(settings, context_s=30, max_hr_range_bpm=7)
    variants = {
        "context30_hr7": nonoverlapping(
            iter_sample_windows(
                directory / "samples.csv", sessions, previous, intervals=intervals
            ),
            presorted=True,
        ),
        "context0_hr7": [],
        "context0_hr5": [],
    }
    ends = {k: {} for k in ("context0_hr7", "context0_hr5")}
    loose = replace(settings, context_s=0, max_hr_range_bpm=7)
    for w in iter_sample_windows(
        directory / "samples.csv", sessions, loose, intervals=intervals
    ):
        key = w["session_id"], w["chain_id"]
        for label, limit in [("context0_hr7", 7), ("context0_hr5", 5)]:
            if w["hr_range_bpm"] <= limit and w["start_s"] >= ends[label].get(key, -1):
                variants[label].append(w)
                ends[label][key] = w["end_s"]
    return compare_variants(variants, sessions, variants["context0_hr5"], settings)


def recovery_variants(directory, delays=(60, 90, 120), settings=SETTINGS):
    """Filter before greedy selection, so newly eligible starts are not lost."""
    intervals = load_table(directory, "intervals")
    grouped = defaultdict(list)
    for i in intervals:
        grouped[i["session_id"]].append(i)
    rules = {
        delay: {sid: recovery_exclusions(rows, delay) for sid, rows in grouped.items()}
        for delay in delays
    }
    selected = {delay: [] for delay in ("baseline", *delays)}
    ends = {delay: {} for delay in selected}
    for w in iter_sample_windows(
        directory / "samples.csv", load_table(directory, "sessions"), settings
    ):
        key = w["session_id"], w["chain_id"]
        for delay, rows in selected.items():
            if delay != "baseline" and exclusion_reason(
                w["context_start_s"], w["end_s"], rules[delay].get(w["session_id"], ())
            ):
                continue
            if w["start_s"] >= ends[delay].get(key, -1):
                rows.append(w)
                ends[delay][key] = w["end_s"]
    return selected


def evaluate_recovery_delays(directory, settings=SETTINGS):
    variants = recovery_variants(directory, settings=settings)
    return compare_variants(
        variants, load_table(directory, "sessions"), variants[120], settings
    )


def evaluate(directory, settings=SETTINGS):
    windows = nonoverlapping(iter_table(directory, "hr_windows"), presorted=True)
    sessions = load_table(directory, "sessions")
    days = defaultdict(list)
    for w in windows:
        days[w["date"]].append(w)
    errors = {kind: defaultdict(list) for kind in ("log", "linear")}
    strata = {kind: defaultdict(list) for kind in errors}
    for day, test in sorted(days.items()):
        before = date.fromisoformat(day) - timedelta(days=1)
        fits = {
            kind: fit_day(windows, before, settings, kind=kind, sessions=sessions)
            for kind in errors
        }
        for w in test:
            hr = w["avg_heart_rate_bpm"]
            if w["speed_mps"] <= 0 or any(
                fit["model"] is None for fit in fits.values()
            ):
                continue
            for kind, fit in fits.items():
                residual = pace_at(fit["model"], hr) - w["pace_s_per_km"]
                errors[kind][w["session_id"]].append(residual)
                strata[kind]["hr_" + str(int(hr // 10) * 10)].append(residual)
                strata[kind][
                    "elapsed_" + str(int(w["start_s"] // 1800) * 30) + "_min"
                ].append(residual)
                strata[kind]["period_" + day[:7]].append(residual)
                lo, hi = fit["observed_domain_bpm"]
                strata[kind][
                    "extrapolated" if not lo <= hr <= hi else "within_observed_range"
                ].append(residual)
    return {
        kind: dict(
            sessions=len(groups),
            windows=sum(map(len, groups.values())),
            session_balanced_mae_s_per_km=mean(
                mean(abs(e) for e in es) for es in groups.values()
            )
            if groups
            else None,
            median_session_bias_s_per_km=median(median(es) for es in groups.values())
            if groups
            else None,
            residual_groups={
                key: dict(
                    n=len(es),
                    mean_error_s_per_km=mean(es),
                    mae_s_per_km=mean(abs(e) for e in es),
                )
                for key, es in strata[kind].items()
            },
        )
        for kind, groups in errors.items()
    }


if __name__ == "__main__":
    directory = Path("data")
    windows = nonoverlapping(iter_table(directory, "hr_windows"), presorted=True)
    print(
        json.dumps(
            compare_variants(
                {"daily": windows}, load_table(directory, "sessions"), windows
            ),
            indent=2,
        )
    )
