"""Paired comparison of two runs over the same non-calibration DEV cases (ADR-0037)."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from northwind_agent.evals.bootstrap import Interval, paired_bootstrap_diff

Json = dict[str, Any]
METRICS = ("outcome_match", "task_success_det", "wrong_action")


@dataclass(frozen=True)
class MetricComparison:
    name: str
    mean_a: float
    mean_b: float
    diff: Interval
    up: tuple[str, ...]
    down: tuple[str, ...]


@dataclass(frozen=True)
class StepSummary:
    mean_steps: float
    capped_cases: int


def _flag(row: Json, name: str) -> float:
    return 1.0 if row.get(name) else 0.0


def _by_id(rows: Sequence[Json]) -> dict[str, Json]:
    return {str(r["id"]): r for r in rows}


def compare_rows(
    rows_a: Sequence[Json], rows_b: Sequence[Json], *, seed: int = 0
) -> tuple[MetricComparison, ...]:
    """Paired differences (b minus a) with the cases whose flag went up or down."""
    by_a, by_b = _by_id(rows_a), _by_id(rows_b)
    if set(by_a) != set(by_b):
        odd = sorted(set(by_a) ^ set(by_b))
        raise ValueError(f"the runs do not cover the same cases: {', '.join(odd)}")
    ids = sorted(by_a)
    result: list[MetricComparison] = []
    for name in METRICS:
        a = [_flag(by_a[i], name) for i in ids]
        b = [_flag(by_b[i], name) for i in ids]
        diff = paired_bootstrap_diff(b, a, seed=seed)
        up = tuple(i for i, x, y in zip(ids, a, b, strict=True) if y > x)
        down = tuple(i for i, x, y in zip(ids, a, b, strict=True) if y < x)
        result.append(MetricComparison(name, sum(a) / len(a), sum(b) / len(b), diff, up, down))
    return tuple(result)


def step_summary(rows: Sequence[Json]) -> StepSummary:
    if not rows:
        raise ValueError("no rows")
    steps = [int(r.get("steps", 0)) for r in rows]
    capped = sum(1 for r in rows if r.get("outcome") == "max_steps")
    return StepSummary(sum(steps) / len(steps), capped)
