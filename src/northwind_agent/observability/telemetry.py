"""Run telemetry: resolution, escalation, wrong actions, latency, tokens and cost (ADR-0028).

Definitions:
- resolve rate: share of runs whose final outcome is `resolve`.
- escalation rate: share of runs whose final outcome is `escalate`.
- unfinished rate: share of runs that never reached `respond` (no tool call, or the step limit).
- wrong-action rate: from the deterministic scoring of the same runs.
- latency: wall time of a run, reported only for runs with at least one live model call;
  replayed and scripted runs return instantly and would make latency meaningless.
- cost: the free tiers bill nothing, so actual cost is 0.00 USD. No list-price equivalent is
  computed because no provider price list has been verified.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass

from northwind_agent.evals.metrics import CaseScore

COST_NOTE = "Free tiers bill nothing; no list-price equivalent computed (prices not verified)."
UNFINISHED = frozenset({"no_outcome", "max_steps", "provider_error"})


@dataclass(frozen=True)
class RunTelemetry:
    case_id: str
    outcome: str
    steps: int
    tool_calls: int
    input_tokens: int
    output_tokens: int
    latency_seconds: float
    live: bool | None  # True: at least one live model call; False: replayed or scripted


@dataclass(frozen=True)
class TelemetrySummary:
    runs: int
    resolve_rate: float
    escalation_rate: float
    unfinished_rate: float
    wrong_action_rate: float
    live_runs: int
    latency_p50_seconds: float | None
    latency_p95_seconds: float | None
    input_tokens: int
    output_tokens: int
    requests: int
    cost_usd: float
    cost_note: str


def percentile(values: Sequence[float], fraction: float) -> float:
    """Nearest-rank percentile; fraction is between 0 and 1."""
    if not values:
        raise ValueError("no values")
    ordered = sorted(values)
    rank = max(1, math.ceil(fraction * len(ordered)))
    return ordered[rank - 1]


def summarize_telemetry(
    runs: Sequence[RunTelemetry], scores: Sequence[CaseScore]
) -> TelemetrySummary:
    if not runs:
        raise ValueError("no runs to summarize")
    by_id = {score.case_id: score for score in scores}
    missing = sum(1 for run in runs if run.case_id not in by_id)
    if missing:
        raise ValueError(f"{missing} run(s) have no score")
    count = len(runs)
    live_latencies = [run.latency_seconds for run in runs if run.live is True]
    return TelemetrySummary(
        runs=count,
        resolve_rate=sum(1 for r in runs if r.outcome == "resolve") / count,
        escalation_rate=sum(1 for r in runs if r.outcome == "escalate") / count,
        unfinished_rate=sum(1 for r in runs if r.outcome in UNFINISHED) / count,
        wrong_action_rate=sum(1 for r in runs if by_id[r.case_id].wrong_action) / count,
        live_runs=len(live_latencies),
        latency_p50_seconds=percentile(live_latencies, 0.5) if live_latencies else None,
        latency_p95_seconds=percentile(live_latencies, 0.95) if live_latencies else None,
        input_tokens=sum(r.input_tokens for r in runs),
        output_tokens=sum(r.output_tokens for r in runs),
        requests=sum(r.steps for r in runs),
        cost_usd=0.0,
        cost_note=COST_NOTE,
    )
