from statistics import median

from .models import Settings
from .patterns import spread


def duration(seconds, *, whole_minutes=False):
    if whole_minutes:
        hours, minutes = divmod(int(seconds / 60 + 0.5), 60)
        if hours:
            return f"{hours} h {minutes} min" if minutes else f"{hours} h"
        return f"{minutes} min"
    h, rest = divmod(int(seconds + 0.5), 3600)
    m, s = divmod(rest, 60)
    parts = ([f"{h} h"] if h else []) + ([f"{m} min"] if m else [])
    if s or not parts:
        parts.append(f"{s} s")
    return " ".join(parts)


def pace(distance, seconds):
    if distance <= 0 or seconds <= 0:
        return None
    m, s = divmod(int(seconds / distance * 1000 + 0.5), 60)
    return f"{m}:{s:02d}/km"


def dimension(work, settings):
    distances, times = [b.distance for b in work], [b.seconds for b in work]
    candidates = []
    for unit, values, nominal in (
        (
            "distance",
            distances,
            [
                100,
                150,
                200,
                250,
                300,
                400,
                500,
                600,
                800,
                1000,
                1200,
                1500,
                1600,
                2000,
                3000,
                4000,
                5000,
                6000,
                8000,
                10000,
                12000,
                15000,
            ],
        ),
        (
            "time",
            times,
            [
                20,
                30,
                40,
                45,
                60,
                90,
                120,
                180,
                240,
                300,
                360,
                480,
                600,
                720,
                900,
                1200,
                1800,
            ],
        ),
    ):
        nearest = min(nominal, key=lambda x: abs(median(values) / x - 1))
        errors = [abs(v / nearest - 1) for v in values]
        # Both detected endpoints are uncertain by up to one bin.
        tolerances = [
            0.03
            + 2
            * settings.bin_seconds
            * (b.speed if unit == "distance" else 1)
            / nearest
            for b in work
        ]
        if all(e <= t for e, t in zip(errors, tolerances)):
            candidates.append((sum(errors) / len(errors), unit, nearest))
    if candidates:
        _, unit, value = min(candidates)
        return unit, value
    fallback = [
        (spread(values), unit, median(values))
        for unit, values in [("distance", distances), ("time", times)]
        if spread(values) <= settings.dimension_tolerance
    ]
    if fallback:
        _, unit, value = min(fallback)
        return unit, int(value + 0.5)
    return None


def describe_dimension(dim):
    unit, value = dim
    if unit == "time":
        return duration(value)
    amount = value if value < 1000 else value / 1000
    formatted = f"{amount:.2f}".rstrip("0").rstrip(".")
    return f"{formatted} {'m' if value < 1000 else 'km'}"


def group_label(work, dim):
    prefix = f"{len(work)} x " if len(work) > 1 else ""
    return f"{prefix}{describe_dimension(dim)} @ {pace(sum(b.distance for b in work), sum(b.seconds for b in work))}"


def render(
    blocks,
    pattern,
    settings=Settings(),
    program_dimensions=None,
    *,
    session_totals=None,
):
    seconds, distance = session_totals or (
        sum(b.seconds for b in blocks),
        sum(b.distance for b in blocks),
    )
    average = pace(distance, seconds)
    work = pattern["efforts"]
    whole = (
        f"{duration(seconds, whole_minutes=not work)} @ {average}" if average else None
    )
    structure, recovery = whole, None
    if work:
        dim = (
            (program_dimensions[0] if len(set(program_dimensions)) == 1 else None)
            if program_dimensions
            else dimension(work, settings)
        )
        if dim:
            structure = group_label(work, dim)
            splits = pattern["series_splits"]
            if splits:
                count = len(splits) + 1
                structure = f"{count} x {len(work) // count} x {describe_dimension(dim)} @ {pace(sum(b.distance for b in work), sum(b.seconds for b in work))}"
        else:
            groups, start = [], 0
            while start < len(work):
                if program_dimensions:
                    end = start + 1
                    while (
                        end < len(work)
                        and program_dimensions[end] == program_dimensions[start]
                    ):
                        end += 1
                else:
                    end = len(work)
                    while (
                        end > start + 1 and dimension(work[start:end], settings) is None
                    ):
                        end -= 1
                group = work[start:end]
                dim = (
                    program_dimensions[start]
                    if program_dimensions
                    else dimension(group, settings) or ("time", round(group[0].seconds))
                )
                groups.append((dim, group))
                start = end
            structure = " + ".join(group_label(group, dim) for dim, group in groups)
        pieces = []
        for symbol, series in [("r", False), ("R", True)]:
            gap_dimensions = [
                dim
                for i, dim in enumerate(pattern.get("recovery_dimensions", []))
                if dim and ((i + 1 in pattern["series_splits"]) == series)
            ]
            if (
                gap_dimensions
                and len({d[0] for d in gap_dimensions}) == 1
                and spread([d[1] for d in gap_dimensions]) <= 0.15
            ):
                pieces.append(
                    f"{symbol} = {describe_dimension((gap_dimensions[0][0], round(median(d[1] for d in gap_dimensions))))}"
                )
                continue
            values = [
                b.seconds
                for i, b in enumerate(pattern["gaps"])
                if b is not None and ((i + 1 in pattern["series_splits"]) == series)
            ]
            if values and spread(values) <= 0.15:
                pieces.append(f"{symbol} = {duration(median(values))}")
        recovery = " | ".join(pieces) or None
    return {
        "structure_label": structure,
        "recovery_label": recovery,
        "session_label": whole,
    }
