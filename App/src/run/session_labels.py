from .labels import pace, duration
from .easy_runs import CONTINUOUS_EASY_CATEGORIES


def clock(seconds):
    value = int(seconds + 0.5)
    hours, rest = divmod(value, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def canonical_label(
    description, category, distance, seconds, event_effort=None, *, whole_run=False
):
    if whole_run or category == "long/steady" or category in CONTINUOUS_EASY_CATEGORIES:
        return f"{duration(seconds, whole_minutes=True)} @ {pace(distance, seconds)}"
    structure = description["structure_label"].replace("×", "x")
    if category.startswith("performance/"):
        work = (
            description.get("recorded_workout") or description.get("pattern", {})
        ).get("efforts", [])
        if event_effort:
            distance, seconds = event_effort["distance"], event_effort["seconds"]
        elif category == "performance/test" and len(work) == 1:
            distance, seconds = work[0]["distance"], work[0]["seconds"]
        return (
            f"{distance / 1000:.2f} km @ {pace(distance, seconds)} | {clock(seconds)}"
        )
    return structure
