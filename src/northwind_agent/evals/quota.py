"""Requests-per-day and tokens-per-day tracking against the recorded free-tier limits.

The day boundary is a caller-supplied YYYY-MM-DD string (UTC by default via today_utc).
Provider reset times are NOT verified; the routine and milestone fractions from ADR-0016 keep
runs well inside the limits regardless. The pre-flight projection uses measured averages only.
"""

import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from northwind_agent.budget import LimitsConfig, ModelLimits, run_budget


@dataclass(frozen=True)
class Usage:
    requests: int
    tokens: int


@dataclass(frozen=True)
class Preflight:
    ok: bool
    projected_requests: int
    projected_tokens: int
    run_request_budget: int
    run_token_budget: int | None
    daily_requests_left: int
    daily_tokens_left: int | None
    min_seconds_between_requests: float
    minimum_wall_seconds: float
    problems: tuple[str, ...]


class QuotaExceeded(RuntimeError):
    """One more request would pass a recorded daily limit."""


class NoMeasurements(ValueError):
    """A projection was requested without measured averages."""


def today_utc() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


class QuotaTracker:
    def __init__(self, path: Path, config: LimitsConfig) -> None:
        self._path = path
        self._config = config

    def _limits(self, provider: str, model: str) -> ModelLimits:
        try:
            return self._config.models[(provider, model)]
        except KeyError:
            raise KeyError(f"no recorded limits for {provider} / {model}") from None

    def _load(self) -> dict[str, dict[str, dict[str, int]]]:
        if not self._path.exists():
            return {}
        data: dict[str, dict[str, dict[str, int]]] = json.loads(
            self._path.read_text(encoding="utf-8")
        )
        return data

    def used(self, provider: str, model: str, day: str) -> Usage:
        self._limits(provider, model)
        entry = self._load().get(day, {}).get(f"{provider}/{model}", {})
        return Usage(int(entry.get("requests", 0)), int(entry.get("tokens", 0)))

    def record(
        self, provider: str, model: str, day: str, *, requests: int = 1, tokens: int = 0
    ) -> Usage:
        self._limits(provider, model)
        if requests < 0 or tokens < 0:
            raise ValueError("usage cannot be negative")
        data = self._load()
        entry = data.setdefault(day, {}).setdefault(
            f"{provider}/{model}", {"requests": 0, "tokens": 0}
        )
        entry["requests"] += requests
        entry["tokens"] += tokens
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temp = self._path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        temp.replace(self._path)
        return Usage(entry["requests"], entry["tokens"])

    def preflight(
        self,
        provider: str,
        model: str,
        day: str,
        *,
        planned_cases: int,
        avg_requests_per_case: float | None,
        avg_tokens_per_case: float | None,
        milestone: bool = False,
    ) -> Preflight:
        if not avg_requests_per_case or not avg_tokens_per_case:
            raise NoMeasurements("no measured averages: run a small pilot first")
        limits = self._limits(provider, model)
        budget = run_budget(self._config, provider, model, milestone=milestone)
        used = self.used(provider, model, day)
        projected_requests = math.ceil(planned_cases * avg_requests_per_case)
        projected_tokens = math.ceil(planned_cases * avg_tokens_per_case)
        requests_left = max(0, limits.rpd - used.requests)
        tokens_left = None if limits.tpd is None else max(0, limits.tpd - used.tokens)

        problems: list[str] = []
        if projected_requests > budget.max_requests:
            problems.append("run request budget exceeded")
        if budget.max_tokens is not None and projected_tokens > budget.max_tokens:
            problems.append("run token budget exceeded")
        if projected_requests > requests_left:
            problems.append("daily request limit would be exceeded")
        if tokens_left is not None and projected_tokens > tokens_left:
            problems.append("daily token limit would be exceeded")

        tokens_per_request = avg_tokens_per_case / avg_requests_per_case
        interval = max(60 / limits.rpm, tokens_per_request * 60 / limits.tpm)
        return Preflight(
            ok=not problems,
            projected_requests=projected_requests,
            projected_tokens=projected_tokens,
            run_request_budget=budget.max_requests,
            run_token_budget=budget.max_tokens,
            daily_requests_left=requests_left,
            daily_tokens_left=tokens_left,
            min_seconds_between_requests=interval,
            minimum_wall_seconds=projected_requests * interval,
            problems=tuple(problems),
        )

    def check_call(self, provider: str, model: str, day: str) -> None:
        """Raise QuotaExceeded when one more request would pass a recorded daily limit.

        This guards the hard daily limits only; the smaller per-run budgets are checked by
        preflight before a run starts.
        """
        limits = self._limits(provider, model)
        used = self.used(provider, model, day)
        if used.requests + 1 > limits.rpd:
            raise QuotaExceeded(f"daily request limit reached for {provider} / {model}")
        if limits.tpd is not None and used.tokens >= limits.tpd:
            raise QuotaExceeded(f"daily token limit reached for {provider} / {model}")
