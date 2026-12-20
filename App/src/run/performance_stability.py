"""Pure sensitivity checks for performance rankings under parameter perturbations."""

from dataclasses import fields, replace
from itertools import product
from math import log
from statistics import mean

from .performance_score import PARAMETERS, performance_value


def neighbors(parameters=PARAMETERS, relative_change=0.1):
    if not 0 < relative_change < 1:
        raise ValueError("Relative change must lie between zero and one.")
    names = [field.name for field in fields(parameters)]
    for name in names:
        for sign in (-1, 1):
            yield replace(
                parameters,
                **{name: getattr(parameters, name) * (1 + sign * relative_change)},
            )
    for signs in product((-1, 1), repeat=len(names)):
        yield replace(
            parameters,
            **{
                name: getattr(parameters, name) * (1 + sign * relative_change)
                for name, sign in zip(names, signs)
            },
        )


def assess(
    summaries,
    parameters=PARAMETERS,
    *,
    relative_change=0.1,
    meaningful_gap=0.01,
    top_n=10,
):
    if len(summaries) < 3 or len({s["session_id"] for s in summaries}) != len(
        summaries
    ):
        raise ValueError("Provide at least three distinct effort summaries.")
    if meaningful_gap <= 0 or top_n <= 0:
        raise ValueError("Comparison gap and top count must be positive.")
    count = len(summaries)

    def ranking(candidate):
        values = [performance_value(s, candidate) for s in summaries]
        order = sorted(
            range(count), key=lambda i: (-values[i], summaries[i]["session_id"])
        )
        ranks = [0] * count
        for rank, index in enumerate(order):
            ranks[index] = rank
        return values, order, ranks

    values, order, ranks = ranking(parameters)
    top = set(order[:top_n])
    pairs = [
        (i, j)
        for i in range(count)
        for j in range(i + 1, count)
        if abs(log(values[i] / values[j])) > log(1 + meaningful_gap)
    ]
    correlations, retention, reversals, movement = [], [], [], []
    ranges = [[rank + 1, rank + 1] for rank in ranks]
    for candidate in neighbors(parameters, relative_change):
        _, other_order, other_ranks = ranking(candidate)
        changes = [abs(a - b) for a, b in zip(ranks, other_ranks)]
        correlations.append(
            1
            - 6
            * sum(value * value for value in changes)
            / (count * (count * count - 1))
        )
        retention.append(len(top & set(other_order[:top_n])) / len(top))
        movement.append(mean(changes))
        if pairs:
            reversals.append(
                sum(
                    (ranks[i] - ranks[j]) * (other_ranks[i] - other_ranks[j]) < 0
                    for i, j in pairs
                )
                / len(pairs)
            )
        for index, rank in enumerate(other_ranks):
            ranges[index][0] = min(ranges[index][0], rank + 1)
            ranges[index][1] = max(ranges[index][1], rank + 1)
    return dict(
        efforts=count,
        perturbations=len(correlations),
        mean_rank_correlation=mean(correlations),
        worst_rank_correlation=min(correlations),
        mean_top_retention=mean(retention),
        worst_top_retention=min(retention),
        mean_absolute_rank_change=mean(movement),
        mean_significant_reversal_rate=mean(reversals) if reversals else 0,
        rank_ranges={
            s["session_id"]: interval for s, interval in zip(summaries, ranges)
        },
    )
