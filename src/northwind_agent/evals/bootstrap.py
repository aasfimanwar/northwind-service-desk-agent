"""Seeded percentile bootstrap confidence intervals (stdlib only).

With a small number of cases the intervals are wide; that is reported, not hidden.
"""

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Interval:
    estimate: float
    low: float
    high: float
    confidence: float
    resamples: int
    n: int


def _bounds(stats: list[float], confidence: float) -> tuple[float, float]:
    stats.sort()
    count = len(stats)
    alpha = 1 - confidence
    low = stats[max(0, math.floor(alpha / 2 * count))]
    high = stats[min(count - 1, math.ceil((1 - alpha / 2) * count) - 1)]
    return low, high


def bootstrap_mean(
    values: Sequence[float], *, resamples: int = 10_000, confidence: float = 0.95, seed: int = 0
) -> Interval:
    n = len(values)
    if n == 0:
        raise ValueError("cannot bootstrap an empty sample")
    if not 0 < confidence < 1:
        raise ValueError("confidence must be between 0 and 1")
    if resamples < 1:
        raise ValueError("resamples must be positive")
    # Seeded and deterministic on purpose (reproducible resampling); not security related.
    rng = random.Random(seed)  # noqa: S311
    means: list[float] = []
    for _ in range(resamples):
        total = 0.0
        for index in rng.choices(range(n), k=n):
            total += values[index]
        means.append(total / n)
    low, high = _bounds(means, confidence)
    return Interval(sum(values) / n, low, high, confidence, resamples, n)


def paired_bootstrap_diff(
    a: Sequence[float],
    b: Sequence[float],
    *,
    resamples: int = 10_000,
    confidence: float = 0.95,
    seed: int = 0,
) -> Interval:
    """Interval for mean(a - b) where a[i] and b[i] are scores of the same case."""
    diffs = [x - y for x, y in zip(a, b, strict=True)]
    return bootstrap_mean(diffs, resamples=resamples, confidence=confidence, seed=seed)
