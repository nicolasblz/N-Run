"""Typed CSV contract and time-weighted operations on continuous measurements."""

import csv
import math
from bisect import bisect_right, bisect_left
from pathlib import Path

METRICS = (
    "heart_rate_bpm",
    "cadence_spm",
    "power_w",
    "step_length_m",
    "contact_time_ms",
    "vertical_oscillation_mm",
    "vertical_ratio_pct",
    "respiration_bpm",
)
MEANS = tuple("avg_" + x for x in METRICS)
WEATHER_FIELDS = ("temperature_c", "relative_humidity_pct")
SCHEMA_VERSION = 5
COMMON = (
    "session_id",
    "start_s",
    "end_s",
    "duration_s",
    "distance_m",
    "speed_mps",
    "pace_s_per_km",
    *MEANS,
    "max_heart_rate_bpm",
    "hr_coverage",
    "speed_cv",
    "hr_slope_bpm_per_min",
    "grade",
    "terrain_ratio",
)
SCHEMAS = {
    "sessions": (
        "session_id",
        "start_utc",
        "date",
        "title",
        "category",
        "description",
        "structure_label",
        "recovery_label",
        "status",
        "error",
        "elapsed_s",
        "timer_s",
        "measured_s",
        "distance_m",
        "measured_distance_m",
        "pace_s_per_km",
        *MEANS,
        "max_heart_rate_bpm",
        "hr_coverage",
        "measurement_coverage",
        "ascent_m",
        "descent_m",
        "aerobic_effect",
        "anaerobic_effect",
        "training_load_peak",
        "workout_rpe",
        "workout_feel",
        "series_count",
        "repetition_count",
        "work_s",
        "work_distance_m",
        "recovery_s",
        "work_pace_s_per_km",
        "repetition_speed_cv",
        *WEATHER_FIELDS,
    ),
    "samples": (
        "session_id",
        "sample_index",
        "timestamp",
        "elapsed_s",
        "distance_m",
        "speed_mps",
        *METRICS,
        "altitude_m",
        "timer_active",
        "chain_id",
        "valid_duration_s",
        "distance_increment_m",
    ),
    "intervals": (
        "interval_id",
        *COMMON,
        "chain_id",
        "role",
        "series_index",
        "repetition_index",
        "nominal_unit",
        "nominal_value",
        "target_speed_low_mps",
        "target_speed_high_mps",
        "recovery_for",
    ),
    "hr_windows": (
        "window_id",
        "session_id",
        "date",
        "chain_id",
        "start_s",
        "end_s",
        "duration_s",
        "distance_m",
        "speed_mps",
        "pace_s_per_km",
        "avg_heart_rate_bpm",
        "min_heart_rate_bpm",
        "max_heart_rate_bpm",
        "hr_range_bpm",
        "hr_coverage",
        "speed_cv",
        "grade",
        "ascent_m",
        "descent_m",
        "ascent_ratio",
        "descent_ratio",
        "context_start_s",
        "context_end_s",
    ),
    "best_efforts": ("effort_id", *COMMON, "chain_id", "target_unit", "target_value"),
}
TEXT = {
    "session_id",
    "start_utc",
    "date",
    "title",
    "category",
    "description",
    "structure_label",
    "recovery_label",
    "status",
    "error",
    "timestamp",
    "interval_id",
    "role",
    "nominal_unit",
    "recovery_for",
    "window_id",
    "exclusion",
    "effort_id",
    "target_unit",
}


def number(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def load_table(directory, name):
    return list(iter_table(directory, name))


def iter_table(directory, name):
    with (Path(directory) / (name + ".csv")).open(
        encoding="utf-8", newline=""
    ) as stream:
        reader = csv.DictReader(stream)
        fields = list(SCHEMAS[name])
        legacy_weather = name == "sessions" and reader.fieldnames == fields[:-1]
        if reader.fieldnames != fields and not legacy_weather:
            raise ValueError(f"Invalid {name} schema")
        for row in reader:
            parsed = {
                k: (v if k in TEXT else float(v)) if v != "" else None
                for k, v in row.items()
            }
            if any(
                isinstance(v, float) and not math.isfinite(v) for v in parsed.values()
            ):
                raise ValueError(f"Nonfinite value in {name}")
            if legacy_weather:
                parsed["relative_humidity_pct"] = None
            yield parsed


class Track:
    """A single unbroken chain; each point holds the preceding valid measurement."""

    def __init__(self, points):
        self.points = points
        self.times = [points[0]["elapsed_s"] - points[0]["valid_duration_s"]]
        self.distance = [0.0]
        self.integrals = {k: [0.0] for k in (*METRICS, "altitude_m")}
        self.coverage = {k: [0.0] for k in self.integrals}
        for p in points:
            dt = p["valid_duration_s"]
            self.times.append(p["elapsed_s"])
            self.distance.append(self.distance[-1] + p["distance_increment_m"])
            for key in self.integrals:
                good = number(p.get(key))
                self.integrals[key].append(
                    self.integrals[key][-1] + (p[key] * dt if good else 0)
                )
                self.coverage[key].append(self.coverage[key][-1] + (dt if good else 0))

    @staticmethod
    def interpolate(xs, ys, x):
        i = max(0, min(len(xs) - 2, bisect_right(xs, x) - 1))
        width = xs[i + 1] - xs[i]
        return ys[i] + (ys[i + 1] - ys[i]) * ((x - xs[i]) / width if width else 0)

    def area(self, values, a, b):
        return self.interpolate(self.times, values, b) - self.interpolate(
            self.times, values, a
        )

    def summary(self, a, b):
        duration = b - a
        distance = self.area(self.distance, a, b)
        result = dict(
            start_s=a,
            end_s=b,
            duration_s=duration,
            distance_m=distance,
            speed_mps=distance / duration,
            pace_s_per_km=1000 * duration / distance if distance > 0 else None,
        )
        for key in self.integrals:
            covered = self.area(self.coverage[key], a, b)
            if key != "altitude_m":
                result["avg_" + key] = (
                    self.area(self.integrals[key], a, b) / covered if covered else None
                )
        result["hr_coverage"] = (
            self.area(self.coverage["heart_rate_bpm"], a, b) / duration
        )
        return result

    def detail(self, a, b):
        result = self.summary(a, b)
        i, j = (
            max(0, bisect_right(self.times, a) - 1),
            min(len(self.points), bisect_right(self.times, b)),
        )
        pts = self.points[i:j]
        weights = [
            max(
                0,
                min(p["elapsed_s"], b) - max(p["elapsed_s"] - p["valid_duration_s"], a),
            )
            for p in pts
        ]
        speed = result["speed_mps"]
        result["speed_cv"] = (
            math.sqrt(
                sum(
                    w * (p["distance_increment_m"] / p["valid_duration_s"] - speed) ** 2
                    for p, w in zip(pts, weights)
                )
                / (b - a)
            )
            / speed
            if speed
            else None
        )
        hrs = [
            (p["elapsed_s"], p["heart_rate_bpm"], w)
            for p, w in zip(pts, weights)
            if number(p.get("heart_rate_bpm")) and w > 0
        ]
        result["max_heart_rate_bpm"] = max((v for _, v, _ in hrs), default=None)
        if len(hrs) > 1:
            total = sum(w for _, _, w in hrs)
            tx = sum(t * w for t, _, w in hrs) / total
            hy = sum(v * w for _, v, w in hrs) / total
            denom = sum(w * (t - tx) ** 2 for t, _, w in hrs)
            result["hr_slope_bpm_per_min"] = (
                60 * sum(w * (t - tx) * (v - hy) for t, v, w in hrs) / denom
                if denom
                else None
            )
        alt = [
            p["altitude_m"]
            for p, w in zip(pts, weights)
            if w > 0 and number(p.get("altitude_m"))
        ]
        result["grade"] = (
            (alt[-1] - alt[0]) / result["distance_m"]
            if len(alt) > 1 and result["distance_m"] > 0
            else None
        )
        result["terrain_ratio"] = (
            sum(abs(y - x) for x, y in zip(alt, alt[1:])) / result["distance_m"]
            if len(alt) > 1 and result["distance_m"] > 0
            else None
        )
        return result

    def best(self, unit, target):
        xs = self.times if unit == "time" else self.distance
        if xs[-1] - xs[0] < target:
            return None
        candidates = sorted(
            set(
                [x for x in xs if x + target <= xs[-1]]
                + [x - target for x in xs if x - target >= xs[0]]
            )
        )
        winner = None
        score = -math.inf
        for start in candidates:
            end = start + target
            a = (
                start
                if unit == "time"
                else self.interpolate(self.distance, self.times, start)
            )
            if unit == "time":
                b = end
            else:
                index = bisect_left(self.distance, end)
                b = (
                    self.times[index]
                    if index < len(self.distance) and self.distance[index] == end
                    else self.interpolate(self.distance, self.times, end)
                )
            if b <= a:
                continue
            dist = self.area(self.distance, a, b)
            value = dist / (b - a)
            if value > score:
                score = value
                winner = (a, b)
        return self.detail(*winner) if winner else None
