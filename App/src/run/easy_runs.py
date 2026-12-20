"""Final interpretation of continuous easy runs after classification."""

from statistics import median

CONTINUOUS_EASY_CATEGORIES = frozenset(("easy/easy_run", "easy/base", "easy/warm_up"))
MIN_EASY_PACE_RATIO = 0.85


def steady_windows(windows):
    """Remove incidental accelerations relative to the run's typical eligible pace."""
    windows = list(windows)
    if not windows:
        return windows
    typical_pace = median(1000 * w["duration_s"] / w["distance_m"] for w in windows)
    return [
        w
        for w in windows
        if 1000 * w["duration_s"] / w["distance_m"]
        >= MIN_EASY_PACE_RATIO * typical_pace
    ]
