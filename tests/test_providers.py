import dataclasses
import json
from pathlib import Path

import pytest

from northwind_agent.budget import LimitsConfig, ModelLimits
from northwind_agent.evals.cassette import Cassette, CassetteMiss, Mode, request_hash
from northwind_agent.evals.quota import QuotaExceeded, QuotaTracker
from northwind_agent.providers.cassette_provider import CassetteProvider
from northwind_agent.providers.testing import ScriptedProvider
from northwind_agent.providers.types import (
    ChatRequest,
    ChatResponse,
    Message,
    ToolInvocation,
    ToolSpec,
    Usage,
)

DAY = "2026-12-01"
BASE = ChatRequest(
    provider="groq",
    model="m",
    system="You are a service desk agent.",
    messages=(Message("user", "My VPN client will not connect."),),
    tools=(
        ToolSpec("lookup_user", "Look up a user", {"type": "object", "properties": {"upn": {}}}),
    ),
)
RESPONSE = ChatResponse(
    text=None,
    tool_calls=(ToolInvocation("c1", "lookup_user", {"upn": "a@x"}),),
    usage=Usage(120, 30),
    finish_reason="tool_calls",
)


def make_tracker(tmp_path: Path, rpd: int = 1000) -> QuotaTracker:
    limits = ModelLimits("groq", "m", rpm=30, rpd=rpd, tpm=8000, tpd=200_000)
    config = LimitsConfig(
        models={("groq", "m"): limits}, routine_fraction=0.25, milestone_fraction=0.6
    )
    return QuotaTracker(tmp_path / "usage.json", config)


def test_every_request_field_changes_the_cassette_key() -> None:
    variants = [
        BASE,
        dataclasses.replace(BASE, provider="gemini"),
        dataclasses.replace(BASE, model="other"),
        dataclasses.replace(BASE, system="different"),
        dataclasses.replace(BASE, messages=(Message("user", "different"),)),
        dataclasses.replace(BASE, tools=()),
        dataclasses.replace(BASE, response_schema={"type": "object"}),
        dataclasses.replace(BASE, temperature=0.7),
        dataclasses.replace(BASE, max_output_tokens=2048),
    ]
    hashes = {request_hash(v.to_json()) for v in variants}
    assert len(hashes) == len(variants)
    assert request_hash(BASE.to_json()) == request_hash(dataclasses.replace(BASE).to_json())


def test_response_round_trips_through_json() -> None:
    wire = json.loads(json.dumps(RESPONSE.to_json()))
    assert ChatResponse.from_json(wire) == RESPONSE


def test_record_then_replay_spends_one_live_call(tmp_path: Path) -> None:
    scripted = ScriptedProvider([RESPONSE])
    recorder = CassetteProvider(Cassette(tmp_path / "c", Mode.RECORD), scripted)
    assert recorder.complete(BASE) == RESPONSE
    assert recorder.complete(BASE) == RESPONSE
    assert len(scripted.requests) == 1
    replayer = CassetteProvider(Cassette(tmp_path / "c", Mode.REPLAY))
    assert replayer.complete(BASE) == RESPONSE


def test_replay_miss_says_re_record_required(tmp_path: Path) -> None:
    provider = CassetteProvider(Cassette(tmp_path, Mode.REPLAY))
    with pytest.raises(CassetteMiss, match="re-record required"):
        provider.complete(BASE)


def test_recording_without_a_live_provider_fails_clearly(tmp_path: Path) -> None:
    provider = CassetteProvider(Cassette(tmp_path, Mode.RECORD))
    with pytest.raises(RuntimeError, match="no live provider"):
        provider.complete(BASE)


def test_only_live_calls_are_counted_against_the_quota(tmp_path: Path) -> None:
    tracker = make_tracker(tmp_path)
    provider = CassetteProvider(
        Cassette(tmp_path / "c", Mode.RECORD),
        ScriptedProvider([RESPONSE]),
        tracker=tracker,
        day=lambda: DAY,
    )
    provider.complete(BASE)
    provider.complete(BASE)  # served from the cassette
    usage = tracker.used("groq", "m", DAY)
    assert (usage.requests, usage.tokens) == (1, 150)


def test_daily_limit_blocks_the_live_call_before_it_is_made(tmp_path: Path) -> None:
    tracker = make_tracker(tmp_path, rpd=2)
    tracker.record("groq", "m", DAY, requests=2, tokens=10)
    scripted = ScriptedProvider([RESPONSE])
    provider = CassetteProvider(
        Cassette(tmp_path / "c", Mode.RECORD), scripted, tracker=tracker, day=lambda: DAY
    )
    with pytest.raises(QuotaExceeded, match="daily request limit"):
        provider.complete(BASE)
    assert scripted.requests == []


def test_scripted_provider_runs_out_loudly() -> None:
    with pytest.raises(RuntimeError, match="no responses left"):
        ScriptedProvider([]).complete(BASE)
