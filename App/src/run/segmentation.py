from itertools import groupby
from math import log
from statistics import median

from .models import Block, Sample, Settings


def bins(samples, width):
    result = []
    for chain, group in groupby(samples, key=lambda s: s.chain):
        start = end = None
        distance = speed_sum = elapsed = 0.0
        for s in group:
            cursor = s.start
            while cursor < s.end - 1e-8:
                if start is None:
                    start = cursor
                take = min(width - elapsed, s.end - cursor)
                distance += s.distance * take / s.seconds
                speed_sum += s.speed * take
                elapsed += take
                cursor += take
                end = cursor
                if elapsed >= width - 1e-8:
                    result.append(
                        Sample(start, end, distance, speed_sum / elapsed, chain)
                    )
                    start = None
                    distance = speed_sum = elapsed = 0.0
        if elapsed > 1e-8:
            result.append(Sample(start, end, distance, speed_sum / elapsed, chain))
    return result


def optimal_partition(samples, settings):
    n = len(samples)
    values = [s.speed for s in samples]
    # Suppress isolated excursions without moving a sustained change in level.
    clean = [
        median(values[max(0, i - 1) : min(n, i + 2)]) if 0 < i < n - 1 else v
        for i, v in enumerate(values)
    ]
    noise = median(abs(a - b) for a, b in zip(values, clean)) * 1.4826
    penalty = max(
        settings.penalty_floor,
        noise**2 * settings.bin_seconds * settings.penalty_noise_factor * log(n + 1),
    )
    w, x, xx = [0.0], [0.0], [0.0]
    for sample, value in zip(samples, clean):
        weight = sample.seconds
        w.append(w[-1] + weight)
        x.append(x[-1] + weight * value)
        xx.append(xx[-1] + weight * value * value)
    cost, previous = [float("inf")] * (n + 1), [0] * (n + 1)
    cost[0] = -penalty
    for end in range(1, n + 1):
        for start in range(end):
            duration = w[end] - w[start]
            if duration < settings.min_segment_seconds and not (
                start == 0 and end == n
            ):
                continue
            total = x[end] - x[start]
            candidate = (
                cost[start]
                + max(0.0, xx[end] - xx[start] - total * total / duration)
                + penalty
            )
            if candidate < cost[end]:
                cost[end], previous[end] = candidate, start
    edges, end = [], n
    while end:
        start = previous[end]
        edges.append((start, end))
        end = start
    return list(reversed(edges))


def combine(blocks):
    seconds = sum(b.seconds for b in blocks)
    return Block(
        blocks[0].start,
        blocks[-1].end,
        sum(b.distance for b in blocks),
        seconds,
        sum(b.speed * b.seconds for b in blocks) / seconds,
        blocks[0].chain,
    )


def reconstruct(samples, settings=Settings()):
    result = []
    for chain, group in groupby(
        bins(samples, settings.bin_seconds), key=lambda s: s.chain
    ):
        part = list(group)
        blocks = []
        for left, right in optimal_partition(part, settings):
            chunk = part[left:right]
            seconds = sum(s.seconds for s in chunk)
            blocks.append(
                Block(
                    chunk[0].start,
                    chunk[-1].end,
                    sum(s.distance for s in chunk),
                    seconds,
                    sum(s.speed * s.seconds for s in chunk) / seconds,
                    chain,
                )
            )
        # Merge the smallest adjacent contrast first; never merge across a gap.
        while len(blocks) > 1:
            differences = [
                abs(a.speed - b.speed) / max(a.speed, b.speed, 0.01)
                for a, b in zip(blocks, blocks[1:])
            ]
            i = min(range(len(differences)), key=differences.__getitem__)
            if differences[i] >= settings.merge_relative:
                break
            blocks[i : i + 2] = [combine(blocks[i : i + 2])]
        result.extend(blocks)
    return result
