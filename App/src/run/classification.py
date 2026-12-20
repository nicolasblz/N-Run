from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
import re
from statistics import median
from unicodedata import normalize


class Category(StrEnum):
    EASY = "easy/easy_run"
    BASE = "easy/base"
    WARM_UP = "easy/warm_up"
    ACTIVATION = "easy/activation"
    LONG_STEADY = "long/steady"
    LONG_INTERVALS = "long/intervals"
    SPEED = "speed"
    SPRINT = "sprint"
    THRESHOLD = "threshold"
    SPECIFIC_5K = "specific/5k"
    SPECIFIC_10K = "specific/10k"
    SPECIFIC_HALF = "specific/half_marathon"
    SPECIFIC_MARATHON = "specific/marathon"
    RACE = "performance/race"
    TEST = "performance/test"
    OTHER = "other"


def normalized(text):
    ascii_text = normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", ascii_text.replace("+", " plus ")).strip()


EASY = re.compile(
    r"\b(?:ef|endurance fondamentale|footing|recuperation|recovery|easy run)\b"
)
LONG = re.compile(r"\b(?:sortie longue|long run|sl)\b")
WARM_UP = re.compile(r"\b(?:echauffement|warm up|warmup)\b")
TEST = re.compile(r"\b(?:tentative|test|contre la montre|time trial)\b")
ACTIVATION = re.compile(r"\b(?:j\s*-?\s*\d+|activation|deblocage)\b")
THRESHOLD = re.compile(r"\b(?:seuil|tempo|threshold)\b")
SPEED = re.compile(r"\b(?:vma|vitesse|speed)\b")
RACE = re.compile(r"(?:^| - )(?:competition|race|course officielle)\b")
SPECIFIC = re.compile(
    r"\b(?:spe|specifique|specific)\s+(10\s*k(?:m)?|5\s*k(?:m)?|semi(?: marathon)?|half marathon|marathon)\b"
)
CONTINUOUS_PROGRESSION = re.compile(
    r"\b(?:allure progressive|footing progressif|progressive run)\b"
)
BASE = re.compile(r"(?:^| - )(?:base|endurance active)\b")
LONG_MINUTES = 70
CUT_SHORT_INTERVAL_RULE = "cut_short_interval_workout"


@dataclass(frozen=True)
class Decision:
    category: Category
    rule: str
    evidence: str


@dataclass(frozen=True)
class Work:
    seconds: float
    distance_m: float

    @property
    def pace(self):
        return 1000 * self.seconds / self.distance_m


def work_blocks(description):
    recorded = description.get("recorded_workout")
    pattern = recorded or description["pattern"]
    efforts = [
        Work(b["seconds"], b["distance"])
        for b in pattern["efforts"]
        if b["seconds"] > 0 and b["distance"] > 0
    ]
    if recorded and len(efforts) >= 3 and not any(pattern["gaps"]):
        # Consecutive long-run steps include the easy approach and return.
        faster = [
            b
            for a, b, c in zip(efforts, efforts[1:], efforts[2:])
            if b.pace <= 0.92 * min(a.pace, c.pace)
        ]
        return faster
    return efforts


@dataclass(frozen=True)
class Session:
    identity: str
    day: date
    title: str
    program: str
    minutes: float
    km: float
    work: tuple[Work, ...]
    recorded: bool
    recoveries: tuple[float, ...] = ()
    work_unit: str | None = None
    planned_repetitions: int | None = None
    observed_repetitions: int | None = None

    @property
    def pace(self):
        return self.minutes * 60 / self.km

    @property
    def work_minutes(self):
        return sum(block.seconds for block in self.work) / 60

    @property
    def work_pace(self):
        return (
            sum(block.seconds for block in self.work)
            * 1000
            / sum(block.distance_m for block in self.work)
        )


def make_session(description, history):
    identity = description["identity"]
    folder = identity.split("/")[0]
    day = date.fromisoformat(f"20{folder[:2]}-{folder[2:4]}-{folder[4:6]}")
    title = " - ".join(
        normalized(part) for part in (history.get("name") or "").split(" - ")
    )
    program = ""
    if description.get("label_source") in ("recorded_steps", "matched_program"):
        names = description.get("program", {}).get("names") or [
            w.get("8") for w in history.get("embedded_workouts", [])
        ]
        program = " ".join(normalized(name) for name in names if isinstance(name, str))
    program_match = description.get("program_match") or {}
    verified_plan = program_match.get("status") in ("matched", "no_observed_efforts")
    executed_dimensions = (description.get("recorded_workout") or {}).get("dimensions")
    if not executed_dimensions and program_match.get("status") == "matched":
        executed_dimensions = program_match.get("dimensions")
    units = {dimension[0] for dimension in executed_dimensions or []}
    return Session(
        identity,
        day,
        title,
        program,
        description["timer_seconds"] / 60,
        description["distance_m"] / 1000,
        tuple(work_blocks(description)),
        description.get("label_source") == "recorded_steps",
        tuple(
            b["seconds"]
            for b in (
                description.get("recorded_workout") or description["pattern"]
            ).get("gaps", [])
            if b
        ),
        next(iter(units)) if len(units) == 1 else None,
        planned_repetitions=program_match.get("planned_efforts") if verified_plan else None,
        observed_repetitions=program_match.get("observed_efforts") if verified_plan else None,
    )


def easy_references(sessions):
    """Compute historical and fallback paces from the same eligible runs."""
    candidates = sorted(
        (s.day.toordinal(), s.identity, s.pace)
        for s in sessions
        if not s.recorded and 25 <= s.minutes <= 75 and EASY.search(s.title)
    )
    days = [day for day, _, _ in candidates]
    references, prior = {}, {}
    for session in sessions:
        day = session.day.toordinal()
        start = bisect_left(days, day - 84)
        split = bisect_left(days, day)
        previous = [pace for _, _, pace in candidates[start:split]]
        pace = median(previous) if len(previous) >= 4 else None
        prior[session.identity] = pace
        # Only classification can fall back to nearby runs when history is sparse.
        if pace is None:
            stop = bisect_right(days, day + 84)
            previous.extend(
                value for _, identity, value in candidates[split:stop]
                if identity != session.identity
            )
            if len(previous) >= 4:
                pace = median(previous)
        references[session.identity] = pace
    return references, prior


def cut_short_interval_workout(session, easy_pace):
    planned = session.planned_repetitions
    observed = session.observed_repetitions
    if not easy_pace or not planned or observed is None or observed >= planned:
        return False
    fast = [block for block in session.work if block.pace <= 0.85 * easy_pace]
    fast_seconds = sum(block.seconds for block in fast)
    if len(fast) * 3 >= planned or fast_seconds >= 5 * 60:
        return False
    remaining_distance = session.km * 1000 - sum(block.distance_m for block in fast)
    remaining_time = session.minutes * 60 - fast_seconds
    if remaining_distance <= 0 or remaining_time <= 0:
        return False
    remaining_pace = 1000 * remaining_time / remaining_distance
    return 0.95 <= remaining_pace / easy_pace <= 1.05


def declared_specific(text):
    match = SPECIFIC.search(text)
    if not match:
        return None
    event = match[1]
    if event.startswith("5"):
        return Category.SPECIFIC_5K
    if event.startswith("10"):
        return Category.SPECIFIC_10K
    if event.startswith(("semi", "half")):
        return Category.SPECIFIC_HALF
    return Category.SPECIFIC_MARATHON


def is_sprint(session):
    """Evaluate only work repetitions and the recoveries between them."""
    work = session.work
    if not work or not session.recoveries:
        return False
    return (
        sum(w.distance_m for w in work) < 1500
        and median(w.distance_m / w.seconds for w in work) > 5
        and median(session.recoveries) >= 2 * median(w.seconds for w in work)
    )


def classify(
    session, easy_pace, *, race=False, preparation_match=None, specific_match=None
):
    title = session.title
    context = " ".join((title, session.program))
    activation = bool(ACTIVATION.search(context))
    named_easy = bool(EASY.search(title))
    if race:
        return Decision(Category.RACE, "registered_race", "context")
    if TEST.search(title):
        return Decision(Category.TEST, "declared_test", "context")
    if WARM_UP.search(title) and session.minutes <= 35 and not session.recorded:
        return Decision(Category.WARM_UP, "separate_warm_up", "context")
    if RACE.search(title) and not activation and session.km >= 3:
        return Decision(Category.RACE, "race_title", "context")
    if activation:
        return Decision(Category.ACTIVATION, "pre_race_activation", "context")
    if is_sprint(session):
        return Decision(Category.SPRINT, "short_sprints_with_long_recovery", "measurements")

    continuous = bool(CONTINUOUS_PROGRESSION.search(title))
    declared_long = bool(LONG.search(context))
    long_enough = session.minutes >= LONG_MINUTES
    if cut_short_interval_workout(session, easy_pace):
        category = Category.LONG_STEADY if long_enough else Category.EASY
        return Decision(category, CUT_SHORT_INTERVAL_RULE, "context_and_measurements")
    work_minutes = session.work_minutes
    ratio = session.work_pace / easy_pace if session.work and easy_pace else None
    quality = (
        not continuous
        and work_minutes >= 8
        and (
            session.recorded
            or (
                ratio is not None
                and ratio <= 0.88
                and work_minutes <= 0.8 * session.minutes
            )
        )
    )
    specific = declared_specific(title)
    if specific is None and session.recorded and not named_easy:
        specific = declared_specific(session.program)
    if specific and quality and not (declared_long and long_enough):
        return Decision(specific, "declared_race_pace", "context_and_measurements")
    if (
        specific_match
        and quality
        and not named_easy
        and not (declared_long and long_enough)
        and not SPEED.search(context)
    ):
        return Decision(
            Category(specific_match.category),
            "historical_race_pace",
            "history_and_measurements",
        )
    if THRESHOLD.search(title) or (
        session.recorded and not named_easy and THRESHOLD.search(session.program)
    ):
        return Decision(
            Category.THRESHOLD,
            "declared_threshold",
            "context_and_measurements" if quality else "context",
        )
    if SPEED.search(title) and quality:
        return Decision(Category.SPEED, "declared_speed", "context_and_measurements")

    if declared_long and long_enough:
        category = Category.LONG_INTERVALS if quality else Category.LONG_STEADY
        return Decision(
            category,
            "long_with_work" if quality else "long_continuous",
            "context_and_measurements",
        )
    if preparation_match and quality and not named_easy:
        return Decision(
            Category(preparation_match.category),
            "preparation_race_pace",
            "calendar_and_prior_training",
        )
    if (
        not continuous
        and len(session.work) >= 2
        and ratio is not None
        and ratio <= 0.83
    ):
        typical_seconds = median(block.seconds for block in session.work)
        regular_speed = typical_seconds <= 210 and (
            work_minutes >= 8 or (work_minutes >= 6 and ratio <= 0.80)
        )
        short_speed = (
            session.recorded
            and len(session.work) >= 4
            and typical_seconds <= 90
            and work_minutes >= 2
            and ratio <= 0.80
        )
        if regular_speed or short_speed:
            return Decision(Category.SPEED, "short_fast_repetitions", "measurements")
    if quality and work_minutes >= 12 and ratio is not None and ratio <= 0.88:
        if median(block.seconds for block in session.work) >= 240:
            return Decision(Category.THRESHOLD, "sustained_fast_work", "measurements")

    declared_easy = named_easy and (not quality or (ratio is not None and ratio > 0.88))
    if not declared_easy and (session.recorded or quality or specific):
        return Decision(Category.OTHER, "mixed_or_unclear_work", "insufficient")
    if long_enough:
        return Decision(Category.LONG_STEADY, "long_continuous", "measurements")
    if declared_easy:
        return Decision(Category.EASY, "declared_easy", "context")
    if BASE.search(title) and session.minutes >= 25:
        return Decision(Category.BASE, "declared_base", "context")
    if declared_long:
        category = (
            Category.BASE
            if easy_pace and session.pace < 0.95 * easy_pace
            else Category.EASY
        )
        return Decision(category, "short_continuous_run", "context_and_measurements")
    if easy_pace:
        relative = session.pace / easy_pace
        if relative >= 0.95:
            return Decision(Category.EASY, "near_easy_reference", "measurements")
        if 0.88 <= relative < 0.95 and session.minutes >= 25:
            return Decision(Category.BASE, "moderately_faster_than_easy", "inferred")
    return Decision(Category.OTHER, "insufficient_evidence", "insufficient")
