import asyncio
from pathlib import Path
from typing import Any

import httpx2 as httpx  # the HTTP client of the OpenAI SDK 3.x
import pytest

from northwind_agent.evals.cassette import CassetteMiss, Mode
from northwind_agent.providers.http_cassette import CassetteTransport

BODY: dict[str, Any] = {"model": "m1", "messages": [{"role": "user", "content": "hi"}]}
PATH = "/v1/chat/completions"


def counting_live(calls: list[int], status: int = 200) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(status, json={"ok": True, "usage": {"total_tokens": 7}})

    return httpx.MockTransport(handler)


def post_all(
    transport: CassetteTransport, bodies: list[dict[str, Any]], base: str = "https://a.test"
) -> list[httpx.Response]:
    async def go() -> list[httpx.Response]:
        async with httpx.AsyncClient(transport=transport, base_url=base) as client:
            headers = {"Authorization": "Bearer fake-bearer-123456"}
            return [await client.post(PATH, json=body, headers=headers) for body in bodies]

    return asyncio.run(go())


def test_record_then_replay_spends_one_live_call_and_stores_no_credentials(
    tmp_path: Path,
) -> None:
    calls: list[int] = []
    recorder = CassetteTransport(tmp_path, Mode.RECORD, live=counting_live(calls))
    first, second = post_all(recorder, [BODY, BODY])
    assert first.json() == second.json() == {"ok": True, "usage": {"total_tokens": 7}}
    assert (len(calls), recorder.live_calls, recorder.hits, recorder.requests) == (1, 1, 1, 2)
    files = list(tmp_path.glob("*.json"))
    assert len(files) == 1
    assert "fake-bearer-123456" not in files[0].read_text(encoding="utf-8")
    replayer = CassetteTransport(tmp_path, Mode.REPLAY)
    (replayed,) = post_all(replayer, [BODY])
    assert replayed.json() == first.json()
    assert (replayer.hits, replayer.live_calls) == (1, 0)


def test_the_key_ignores_the_host_but_not_the_body(tmp_path: Path) -> None:
    calls: list[int] = []
    recorder = CassetteTransport(tmp_path, Mode.RECORD, live=counting_live(calls))
    post_all(recorder, [BODY], base="https://one.test")
    post_all(recorder, [BODY], base="https://two.test")
    assert len(calls) == 1
    post_all(recorder, [{**BODY, "temperature": 0.7}])
    assert len(calls) == 2


def test_a_replay_miss_says_re_record_required(tmp_path: Path) -> None:
    with pytest.raises(CassetteMiss, match="re-record required"):
        post_all(CassetteTransport(tmp_path, Mode.REPLAY), [BODY])


def test_requests_with_credential_fields_are_rejected_before_anything_is_stored(
    tmp_path: Path,
) -> None:
    calls: list[int] = []
    recorder = CassetteTransport(tmp_path, Mode.RECORD, live=counting_live(calls))
    with pytest.raises(ValueError, match="credential"):
        post_all(recorder, [{**BODY, "api_key": "x"}])
    assert calls == []
    assert list(tmp_path.glob("*.json")) == []


def test_only_successful_responses_are_cached(tmp_path: Path) -> None:
    calls: list[int] = []
    recorder = CassetteTransport(tmp_path, Mode.RECORD, live=counting_live(calls, status=429))
    first, second = post_all(recorder, [BODY, BODY])
    assert (first.status_code, second.status_code) == (429, 429)
    assert len(calls) == 2
    assert list(tmp_path.glob("*.json")) == []


def test_refresh_overwrites_the_recording(tmp_path: Path) -> None:
    calls: list[int] = []
    CassetteTransport(tmp_path, Mode.RECORD, live=counting_live(calls))
    post_all(CassetteTransport(tmp_path, Mode.RECORD, live=counting_live(calls)), [BODY])
    post_all(CassetteTransport(tmp_path, Mode.REFRESH, live=counting_live(calls)), [BODY])
    assert len(calls) == 2


def test_guard_runs_before_a_live_call_and_on_live_reports_model_and_tokens(
    tmp_path: Path,
) -> None:
    calls: list[int] = []
    seen: list[tuple[str, int]] = []

    def refuse(model: str) -> None:
        raise RuntimeError(f"limit reached for {model}")

    blocked = CassetteTransport(tmp_path, Mode.RECORD, live=counting_live(calls), guard=refuse)
    with pytest.raises(RuntimeError, match="limit reached for m1"):
        post_all(blocked, [BODY])
    assert calls == []
    reporting = CassetteTransport(
        tmp_path,
        Mode.RECORD,
        live=counting_live(calls),
        on_live=lambda model, tokens: seen.append((model, tokens)),
    )
    post_all(reporting, [BODY, BODY])
    assert seen == [("m1", 7)]
