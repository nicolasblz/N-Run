from dataclasses import asdict, dataclass, fields
from hashlib import sha256
import json
from math import isfinite

from .time_windows import RECENT_HISTORY_DAYS


@dataclass(frozen=True)
class WindowSettings:
    warmup_s: int = 300
    window_s: int = 20
    step_s: int = 1
    max_gap_s: float = 3
    max_hr_range_bpm: float = 7
    context_s: int = 0
    speed_bin_s: int = 10
    max_speed_cv: float = 0.07
    min_speed_mps: float = 1.5
    max_ascent_ratio: float = 0.015
    max_descent_ratio: float = 0.015
    altitude_smoothing_s: int = 5
    post_effort_delay_s: int = 90

    def __post_init__(self):
        if any(
            not isfinite(value) or value <= 0
            for value in (
                self.max_ascent_ratio,
                self.max_descent_ratio,
                self.altitude_smoothing_s,
            )
        ):
            raise ValueError("Elevation limits and smoothing duration must be positive")
        if not isfinite(self.post_effort_delay_s) or self.post_effort_delay_s < 0:
            raise ValueError("Post-effort delay must be nonnegative")
        if (
            min(
                self.window_s,
                self.step_s,
                self.speed_bin_s,
                self.max_gap_s,
            )
            <= 0
        ):
            raise ValueError("Progress durations must be positive")
        if self.context_s < 0 or (self.context_s + self.window_s) % self.speed_bin_s:
            raise ValueError("Speed bins must partition the context and window")

    def matches_extraction(self, stored):
        return all(
            stored.get(f.name) == getattr(self, f.name) for f in fields(WindowSettings)
        )


@dataclass(frozen=True)
class ProgressSettings(WindowSettings):
    history_days: int = RECENT_HISTORY_DAYS
    minimum_duration_s: int = 600
    minimum_days: int = 3
    minimum_sessions: int = 8
    minimum_hr_span_bpm: float = 10
    # About 1% speed change per 10 bpm, below which inversion is unstable.
    minimum_relative_speed_slope: float = 0.001
    targets_bpm: tuple = (150, 160, 170, 180, 190)
    targets_pace: tuple = (255, 300, 360, 390)

    def __post_init__(self):
        super().__post_init__()
        if self.history_days <= 0:
            raise ValueError("Progress history must be positive")
        if (
            not isfinite(self.minimum_relative_speed_slope)
            or self.minimum_relative_speed_slope <= 0
        ):
            raise ValueError("Minimum relative speed slope must be finite and positive")
        if any(
            not isfinite(target) or target <= 0
            for target in (*self.targets_bpm, *self.targets_pace)
        ):
            raise ValueError("Progress targets must be finite and positive")

    def fingerprint(self):
        return sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()


SETTINGS = ProgressSettings()
