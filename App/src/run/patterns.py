from statistics import median

from .models import Settings
from .segmentation import combine


def spread(values):
    center = median(values)
    return max(abs(x / center - 1) for x in values) if center > 0 else float("inf")


def has_contrast(fast, slow, settings):
    return fast - slow >= max(settings.effort_absolute, slow * settings.effort_relative)


def series_splits(gaps):
    if len(gaps) < 3 or any(gap is None for gap in gaps):
        return []
    typical = median(gap.seconds for gap in gaps)
    splits = [i + 1 for i, gap in enumerate(gaps) if gap.seconds >= 1.8 * typical]
    edges = [0, *splits, len(gaps) + 1]
    sizes = [right - left for left, right in zip(edges, edges[1:])]
    return splits if min(sizes) >= 2 and len(set(sizes)) == 1 else []


def detect(blocks, settings=Settings()):
    usable = [b for b in blocks if b.seconds >= 15 and b.speed > 0.5]
    if not usable:
        usable = blocks
    ordered = sorted(usable, key=lambda b: b.speed)
    low = high = ordered[0].speed
    best = float("inf")
    for cut in range(1, len(ordered)):
        groups = [ordered[:cut], ordered[cut:]]
        centers = [
            sum(b.speed * min(b.seconds, 180) for b in g)
            / sum(min(b.seconds, 180) for b in g)
            for g in groups
        ]
        error = sum(
            min(b.seconds, 180) * (b.speed - center) ** 2
            for g, center in zip(groups, centers)
            for b in g
        )
        if error < best:
            best, (low, high) = error, centers
    separated = high - low >= settings.effort_absolute and high >= low * (
        1 + settings.effort_relative
    )
    split = (low + high) / 2
    # Keep the detailed timeline, but group adjacent faster plateaus into one effort.
    efforts, indexes = [], []
    for i, b in enumerate(blocks):
        if separated and b.speed > split:
            if indexes and indexes[-1][-1] == i - 1 and blocks[i - 1].chain == b.chain:
                indexes[-1].append(i)
            else:
                indexes.append([i])
    indexes = [g for g in indexes if sum(blocks[i].seconds for i in g) >= 20]
    joined = []
    for group in indexes:
        if joined:
            previous = joined[-1]
            left, right = blocks[previous[-1]], blocks[group[0]]
            if (
                previous[-1] + 1 == group[0]
                and left.chain != right.chain
                and 0 <= right.start - left.end <= settings.effort_pause_seconds
                and abs(left.speed / right.speed - 1)
                <= settings.program_relative_tolerance
            ):
                previous.extend(group)
                continue
        joined.append(group)
    indexes = joined
    if indexes:
        typical = median(sum(blocks[i].seconds for i in g) for g in indexes)
        speeds = [combine([blocks[i] for i in g]).speed for g in indexes]
        typical_speed = median(speeds)
        indexes = [
            g
            for g, speed in zip(indexes, speeds)
            if sum(blocks[i].seconds for i in g) >= typical * 0.25
            and speed >= typical_speed * 0.90
        ]
        # Weak short fluctuations are insufficient to establish interval structure.
        if typical < 180 and high < low * 1.20:
            indexes = []
    # One-sided edge blocks need repeated-pattern support; a lone effort needs both flanks.
    if len(indexes) == 1:
        g = indexes[0]

        def supported_flank(left, right):
            return left.chain == right.chain or (
                0 <= right.start - left.end <= settings.effort_pause_seconds
                and has_contrast(
                    combine([blocks[i] for i in g]).speed,
                    min(left.speed, right.speed),
                    settings,
                )
            )

        if (
            g[0] == 0
            or g[-1] == len(blocks) - 1
            or not supported_flank(blocks[g[0] - 1], blocks[g[0]])
            or not supported_flank(blocks[g[-1]], blocks[g[-1] + 1])
        ):
            indexes = []
    work = [g[0] for g in indexes]
    efforts = [combine([blocks[i] for i in g]) for g in indexes]
    # A single sustained block can be identified; a lone short acceleration remains in the timeline.
    if (
        len(work) == 1
        and efforts[0].seconds < 180
        and (efforts[0].seconds < 30 or high < low * 1.5)
    ):
        work, efforts, indexes = [], [], []
    gaps = []
    for left, right in zip(indexes, indexes[1:]):
        between = blocks[left[-1] + 1 : right[0]]
        gaps.append(
            combine(between)
            if between and blocks[left[-1]].chain == blocks[right[0]].chain
            else None
        )
    # Stops split the signal but are not evidence of an interval recovery.
    supported = sum(
        gap is not None
        and gap.seconds >= min(30, max(10, 0.08 * min(left.seconds, right.seconds)))
        and has_contrast(min(left.speed, right.speed), gap.speed, settings)
        for left, gap, right in zip(efforts, gaps, efforts[1:])
    )
    if gaps and supported * 2 < len(gaps):
        work, efforts, gaps = [], [], []
    series = series_splits(gaps)
    total_seconds = sum(b.seconds for b in blocks)
    work_fraction = sum(b.seconds for b in efforts) / total_seconds
    if (
        len(efforts) > 1
        and work_fraction >= 0.90
        and (
            any(gap is None for gap in gaps)
            or any(a.chain != b.chain for a, b in zip(blocks, blocks[1:]))
        )
    ):
        # Almost uninterrupted running split by stops is not a repeated workout.
        work, efforts, gaps, series, work_fraction = [], [], [], [], 0
    if not efforts:
        # Short transition plateaus must not hide a sustained faster middle block.
        sustained = [i for i, b in enumerate(blocks) if b.seconds >= 180]
        candidates = [
            i
            for left, i, right in zip(sustained, sustained[1:], sustained[2:])
            if i == left + 1
            and right == i + 1
            and has_contrast(
                blocks[i].speed, max(blocks[left].speed, blocks[right].speed), settings
            )
            and 0 <= blocks[i].start - blocks[left].end <= settings.effort_pause_seconds
            and 0
            <= blocks[right].start - blocks[i].end
            <= settings.effort_pause_seconds
            and blocks[i].seconds <= 0.8 * total_seconds
        ]
        if len(sustained) == 3 and len(candidates) == 1:
            work = candidates
            efforts = [blocks[work[0]]]
            work_fraction = efforts[0].seconds / total_seconds
    return {
        "work_indexes": work,
        "efforts": efforts,
        "gaps": gaps,
        "series_splits": series,
        "work_fraction": work_fraction,
        "shape": "intervals"
        if len(work) > 1
        else "sustained_block"
        if work
        else "continuous",
    }
