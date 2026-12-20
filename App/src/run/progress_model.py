"""One robust, invertible pace and heart-rate model per day."""

from collections import Counter
from datetime import date, timedelta
from math import exp, log, isfinite
from .progress_settings import SETTINGS


def nonoverlapping(windows, *, presorted=False):
    ends = {}
    starts = {}
    result = []
    ordered = (
        windows
        if presorted
        else sorted(
            windows, key=lambda r: (r["session_id"], r["chain_id"], r["start_s"])
        )
    )
    for w in ordered:
        key = w["session_id"], w["chain_id"]
        if w["start_s"] < starts.get(key, -1):
            raise ValueError("Heart-rate windows are not chronological within a chain")
        starts[key] = w["start_s"]
        if w["start_s"] >= ends.get(key, -1):
            result.append(w)
            ends[key] = w["end_s"]
    return result


def quantile(values, weights, q):
    limit = sum(weights) * q
    total = 0
    for value, weight in sorted(zip(values, weights)):
        total += weight
        if total >= limit:
            return value
    return max(values)


def robust_fit(points, weights, kind="log"):
    if kind not in ("log", "linear"):
        raise ValueError("Unknown regression specification")
    if not points or len(points) != len(weights):
        return None
    if any(not isfinite(w) or w <= 0 for w in weights):
        return None
    if any(
        not isfinite(p["speed_mps"])
        or p["speed_mps"] <= 0
        or not isfinite(p["avg_heart_rate_bpm"])
        for p in points
    ):
        return None
    xs = [p["avg_heart_rate_bpm"] for p in points]
    ys = [log(p["speed_mps"]) if kind == "log" else p["speed_mps"] for p in points]
    current = weights[:]
    old = None
    for _ in range(50):
        total = sum(current)
        mx = sum(w * x for w, x in zip(current, xs)) / total
        my = sum(w * y for w, y in zip(current, ys)) / total
        variance = sum(w * (x - mx) ** 2 for w, x in zip(current, xs))
        if variance < 1e-10:
            return None
        slope = (
            sum(w * (x - mx) * (y - my) for w, x, y in zip(current, xs, ys)) / variance
        )
        intercept = my - slope * mx
        residuals = [y - intercept - slope * x for x, y in zip(xs, ys)]
        center = quantile(residuals, weights, 0.5)
        scale = max(
            1e-8, 1.4826 * quantile([abs(r - center) for r in residuals], weights, 0.5)
        )
        current = [
            w * min(1, 1.345 * scale / max(abs(r), 1e-12))
            for w, r in zip(weights, residuals)
        ]
        if old and max(abs(intercept - old[0]), abs(slope - old[1])) < 1e-9:
            break
        old = intercept, slope
    if not isfinite(slope) or not isfinite(intercept) or slope <= 1e-8:
        return None
    return dict(intercept=intercept, slope=slope, kind=kind)


def speed_at(model, hr):
    y = model["intercept"] + model["slope"] * hr
    return exp(y) if model["kind"] == "log" else y


def hr_at(model, pace):
    y = 1000 / pace
    return ((log(y) if model["kind"] == "log" else y) - model["intercept"]) / model[
        "slope"
    ]


def pace_at(model, hr):
    return 1000 / speed_at(model, hr)


def fit_pace_relation(points, weights, hr_span, minimum_slope):
    speeds = [p["speed_mps"] for p in points]
    if any(not isfinite(v) or v <= 0 for v in speeds):
        return None
    slow, fast = (quantile(speeds, weights, q) for q in (0.1, 0.9))
    # Fade the correction to zero as the central speed range reaches 50%.
    correction = max(0.0, 1 - (fast / slow - 1) / 0.5)
    fit_weights = weights
    if correction:
        bands = [int(v / 0.25) for v in speeds]
        mass = Counter()
        for band, weight in zip(bands, weights):
            mass[band] += weight
        peak = max(mass.values())
        fit_weights = [
            w * min(8.0, peak / mass[band]) ** correction
            for band, w in zip(bands, weights)
        ]
    model = robust_fit(points, fit_weights)
    if model is None or model["slope"] < minimum_slope:
        return model
    # When most running is at one pace, HR drift can flatten a forward fit.
    # The central spreads give a slope in the same units using both axes.
    slope = model["slope"]
    spread_slope = log(fast / slow) / hr_span
    slope += correction * max(0.0, spread_slope - slope)
    offsets = [
        log(v) - slope * point["avg_heart_rate_bpm"] for v, point in zip(speeds, points)
    ]
    return dict(model, slope=slope, intercept=quantile(offsets, weights, 0.5))


def _prediction_domain(model, observed, settings):
    hr_values = (*observed, *settings.targets_bpm)
    try:
        inverse_targets = [hr_at(model, pace) for pace in settings.targets_pace]
        hr_values = (*hr_values, *inverse_targets)
        lo, hi = min(hr_values), max(hr_values)
        values = (*hr_values, pace_at(model, lo), pace_at(model, hi))
    except (OverflowError, ZeroDivisionError, ValueError):
        return None
    if all(isfinite(value) and value > 0 for value in values):
        return [lo, hi]
    return None


def fit_day(windows, day, settings=SETTINGS, kind="log", sessions=None):
    day = date.fromisoformat(day) if isinstance(day, str) else day
    points = [
        w
        for w in windows
        if 0 <= (day - date.fromisoformat(w["date"])).days < settings.history_days
    ]
    counts = Counter(w["date"] for w in points)
    duration = sum(w["duration_s"] for w in points)
    history = (
        points
        if sessions is None
        else [
            s
            for s in sessions
            if s.get("status") == "ok"
            and 0 <= (day - date.fromisoformat(s["date"])).days < settings.history_days
        ]
    )
    session_count = len({s["session_id"] for s in history})
    result = dict(
        date=day.isoformat(),
        support_days=len(counts),
        support_minutes=duration / 60,
        support_sessions=session_count,
        model=None,
        reason=None,
        points=points,
        weights=[],
    )
    if session_count < settings.minimum_sessions:
        result["reason"] = "insufficient_sessions"
        return result
    if (
        not counts
        or duration < settings.minimum_duration_s
        or len(counts) < settings.minimum_days
    ):
        result["reason"] = "insufficient_history"
        return result
    weights = [
        (1 - (day - date.fromisoformat(w["date"])).days / settings.history_days)
        / counts[w["date"]]
        for w in points
    ]
    result["weights"] = weights
    hrs = [w["avg_heart_rate_bpm"] for w in points]
    hr_span = quantile(hrs, weights, 0.9) - quantile(hrs, weights, 0.1)
    if hr_span <= 0 or hr_span < settings.minimum_hr_span_bpm:
        result["reason"] = "insufficient_hr_span"
        return result
    model = (
        fit_pace_relation(
            points, weights, hr_span, settings.minimum_relative_speed_slope
        )
        if kind == "log"
        else robust_fit(points, weights, kind)
    )
    if model is None:
        result["reason"] = "nonpositive_or_unidentifiable_slope"
        return result
    relative_slope = model["slope"]
    if kind == "linear":
        relative_slope /= max(w["speed_mps"] for w in points)
    if relative_slope < settings.minimum_relative_speed_slope:
        result["reason"] = "unstable_inverse_slope"
        return result
    observed = [min(hrs), max(hrs)]
    domain = _prediction_domain(model, observed, settings)
    if domain is None:
        result["reason"] = "invalid_prediction_domain"
        return result
    result["model"] = model
    result["observed_domain_bpm"] = observed
    result["domain_bpm"] = domain
    return result


def summarize(fit, settings=SETTINGS):
    model = fit["model"]
    paces = dict.fromkeys(str(hr) for hr in settings.targets_bpm)
    heart_rates = dict.fromkeys(str(pace) for pace in settings.targets_pace)
    heart_rate_extrapolated = {}
    if model is not None:
        lo, hi = fit["observed_domain_bpm"]
        for hr in settings.targets_bpm:
            paces[str(hr)] = dict(
                seconds_per_km=pace_at(model, hr),
                support_days=fit["support_days"],
                support_minutes=fit["support_minutes"],
                extrapolated=not lo <= hr <= hi,
            )
        for pace in settings.targets_pace:
            hr = hr_at(model, pace)
            heart_rates[str(pace)] = hr
            heart_rate_extrapolated[str(pace)] = not lo <= hr <= hi
    return dict(
        **{k: v for k, v in fit.items() if k not in ("points", "weights")},
        paces=paces,
        heart_rates=heart_rates,
        heart_rate_extrapolated=heart_rate_extrapolated,
    )


def limit_summary(summary, maximum_hr):
    if maximum_hr is None or summary["model"] is None:
        return summary
    heart_rates = {
        pace: hr if hr is not None and hr <= maximum_hr else None
        for pace, hr in summary["heart_rates"].items()
    }
    return dict(
        summary,
        paces={
            hr: value if float(hr) <= maximum_hr else None
            for hr, value in summary["paces"].items()
        },
        heart_rates=heart_rates,
        heart_rate_extrapolated={
            pace: flag
            for pace, flag in summary["heart_rate_extrapolated"].items()
            if heart_rates[pace] is not None
        },
    )


def timeline(windows, start, end, settings=SETTINGS, sessions=None):
    selected = nonoverlapping(windows)
    return [
        summarize(
            fit_day(selected, start + timedelta(days=i), settings, sessions=sessions),
            settings,
        )
        for i in range((end - start).days + 1)
    ]


def inspect_day(windows, day, settings=SETTINGS, sessions=None, *, maximum_hr=None):
    fit = fit_day(nonoverlapping(windows), day, settings, sessions=sessions)
    result = limit_summary(summarize(fit, settings), maximum_hr)
    result["observations"] = [
        dict(
            heart_rate_bpm=w["avg_heart_rate_bpm"],
            pace_s_per_km=w["pace_s_per_km"],
            session_id=w["session_id"],
            date=w["date"],
            elapsed_s=w["start_s"],
        )
        for w in fit["points"]
    ]
    result["curve"] = []
    if model := fit["model"]:
        lo, hi = fit["domain_bpm"]
        if maximum_hr is not None:
            hi = min(hi, maximum_hr)
        if hi < lo:
            return result
        hrs = {lo + (hi - lo) * i / 100 for i in range(1, 100)}
        hrs.update((lo, hi))
        hrs.update(
            float(hr) for hr, value in result["paces"].items() if value is not None
        )
        hrs.update(hr for hr in result["heart_rates"].values() if hr is not None)
        result["curve"] = [
            dict(heart_rate_bpm=hr, pace_s_per_km=pace_at(model, hr))
            for hr in sorted(hrs)
        ]
    return result
