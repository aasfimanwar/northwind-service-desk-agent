from pathlib import Path

import pytest

from northwind_agent.budget import LimitsConfig, ModelLimits
from northwind_agent.evals.bootstrap import bootstrap_mean, paired_bootstrap_diff
from northwind_agent.evals.cassette import (
    Cassette,
    CassetteMiss,
    Mode,
    mode_from_env,
    request_hash,
)
from northwind_agent.evals.dataset import Json
from northwind_agent.evals.quota import NoMeasurements, QuotaTracker

DAY = "2026-12-01"


# ---- bootstrap ------------------------------------------------------------------------
def test_bootstrap_of_a_constant_sample_is_degenerate() -> None:
    interval = bootstrap_mean([1.0, 1.0, 1.0, 1.0], resamples=200)
    assert (interval.estimate, interval.low, interval.high) == (1.0, 1.0, 1.0)


def test_bootstrap_is_seeded_and_brackets_the_mean() -> None:
    values = [1.0, 0.0, 1.0, 1.0, 0.0, 1.0, 0.0, 1.0, 1.0, 1.0]
    first = bootstrap_mean(values, resamples=2000, seed=7)
    assert bootstrap_mean(values, resamples=2000, seed=7) == first
    assert first.low <= first.estimate <= first.high
    assert first.n == 10


def test_paired_bootstrap_difference() -> None:
    a = [1.0] * 8
    b = [0.0] * 8
    interval = paired_bootstrap_diff(a, b, resamples=200)
    assert (interval.estimate, interval.low, interval.high) == (1.0, 1.0, 1.0)
    with pytest.raises(ValueError, match="zip"):
        paired_bootstrap_diff([1.0, 0.0], [1.0], resamples=10)


def test_bootstrap_rejects_bad_input() -> None:
    with pytest.raises(ValueError, match="empty"):
        bootstrap_mean([])
    with pytest.raises(ValueError, match="confidence"):
        bootstrap_mean([1.0], confidence=1.5)


# ---- cassette -------------------------------------------------------------------------
def test_hash_ignores_key_order_but_not_content() -> None:
    assert request_hash({"a": 1, "b": 2}) == request_hash({"b": 2, "a": 1})
    assert request_hash({"model": "m", "temperature": 0}) != request_hash(
        {"model": "m", "temperature": 1}
    )


def test_replay_miss_says_re_record_required(tmp_path: Path) -> None:
    cassette = Cassette(tmp_path, Mode.REPLAY)
    with pytest.raises(CassetteMiss, match="re-record required"):
        cassette.call({"model": "m", "messages": []}, lambda r: {"text": "x"})


def test_record_then_replay_spends_one_live_call(tmp_path: Path) -> None:
    calls: list[int] = []

    def live(request: Json) -> Json:
        calls.append(1)
        return {"text": "hello"}

    request: Json = {"model": "m", "messages": [{"role": "user", "content": "hi"}]}
    recorder = Cassette(tmp_path, Mode.RECORD)
    assert recorder.call(request, live) == {"text": "hello"}
    assert recorder.call(request, live) == {"text": "hello"}
    assert len(calls) == 1
    replayer = Cassette(tmp_path, Mode.REPLAY)
    assert replayer.call(request, live) == {"text": "hello"}
    assert len(calls) == 1
    assert replayer.hits == 1


def test_refresh_overwrites_the_recording(tmp_path: Path) -> None:
    request: Json = {"model": "m"}
    Cassette(tmp_path, Mode.RECORD).call(request, lambda r: {"text": "old"})
    Cassette(tmp_path, Mode.REFRESH).call(request, lambda r: {"text": "new"})
    assert Cassette(tmp_path, Mode.REPLAY).call(request, lambda r: {}) == {"text": "new"}


def test_requests_with_credentials_are_rejected(tmp_path: Path) -> None:
    cassette = Cassette(tmp_path, Mode.RECORD)
    with pytest.raises(ValueError, match="credential"):
        cassette.call({"model": "m", "headers": {"Authorization": "x"}}, lambda r: {})
    assert list(tmp_path.iterdir()) == []


def test_mode_from_env() -> None:
    assert mode_from_env({}) is Mode.REPLAY
    assert mode_from_env({"CASSETTE_MODE": "record"}) is Mode.RECORD
    with pytest.raises(ValueError, match="CI"):
        mode_from_env({"CI": "true", "CASSETTE_MODE": "record"})
    with pytest.raises(ValueError, match="must be"):
        mode_from_env({"CASSETTE_MODE": "bogus"})
    assert mode_from_env({"CI": "true"}) is Mode.REPLAY


# ---- quota ----------------------------------------------------------------------------
def config() -> LimitsConfig:
    limits = ModelLimits("groq", "m", rpm=30, rpd=1000, tpm=8000, tpd=200_000)
    return LimitsConfig(
        models={("groq", "m"): limits}, routine_fraction=0.25, milestone_fraction=0.6
    )


def test_usage_accumulates_and_persists(tmp_path: Path) -> None:
    path = tmp_path / "usage.json"
    QuotaTracker(path, config()).record("groq", "m", DAY, requests=3, tokens=900)
    tracker = QuotaTracker(path, config())
    tracker.record("groq", "m", DAY, requests=2, tokens=100)
    usage = tracker.used("groq", "m", DAY)
    assert (usage.requests, usage.tokens) == (5, 1000)
    assert tracker.used("groq", "m", "2026-12-02").requests == 0
    with pytest.raises(KeyError, match="no recorded limits"):
        tracker.record("groq", "other", DAY)


def test_preflight_passes_within_the_routine_budget(tmp_path: Path) -> None:
    tracker = QuotaTracker(tmp_path / "u.json", config())
    result = tracker.preflight(
        "groq", "m", DAY, planned_cases=80, avg_requests_per_case=1.0, avg_tokens_per_case=400.0
    )
    assert result.ok
    assert (result.projected_requests, result.projected_tokens) == (80, 32_000)
    assert (result.run_request_budget, result.run_token_budget) == (250, 50_000)
    assert result.min_seconds_between_requests == pytest.approx(3.0)  # token limit binds
    assert result.minimum_wall_seconds == pytest.approx(240.0)


def test_preflight_flags_the_token_budget_and_milestone_allows_more(tmp_path: Path) -> None:
    tracker = QuotaTracker(tmp_path / "u.json", config())
    routine = tracker.preflight(
        "groq",
        "m",
        DAY,
        planned_cases=80,
        avg_requests_per_case=1.0,
        avg_tokens_per_case=1000.0,
    )
    assert not routine.ok
    assert any("token budget" in p for p in routine.problems)
    milestone = tracker.preflight(
        "groq",
        "m",
        DAY,
        planned_cases=80,
        avg_requests_per_case=1.0,
        avg_tokens_per_case=1000.0,
        milestone=True,
    )
    assert milestone.ok


def test_preflight_respects_what_is_already_used_today(tmp_path: Path) -> None:
    tracker = QuotaTracker(tmp_path / "u.json", config())
    tracker.record("groq", "m", DAY, requests=10, tokens=190_000)
    result = tracker.preflight(
        "groq", "m", DAY, planned_cases=80, avg_requests_per_case=1.0, avg_tokens_per_case=400.0
    )
    assert not result.ok
    assert any("daily token limit" in p for p in result.problems)
    assert result.daily_tokens_left == 10_000


def test_preflight_refuses_to_guess_without_measurements(tmp_path: Path) -> None:
    tracker = QuotaTracker(tmp_path / "u.json", config())
    with pytest.raises(NoMeasurements, match="pilot"):
        tracker.preflight(
            "groq", "m", DAY, planned_cases=10, avg_requests_per_case=None, avg_tokens_per_case=None
        )
