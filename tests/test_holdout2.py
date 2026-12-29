"""The second holdout set is frozen and the runner works without a model (ADR-0053)."""

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any

import httpx2 as httpx

from northwind_agent.agent.framework_agent import (
    BASES,
    MessagePreparer,
    ResponseParser,
    build_client,
)
from northwind_agent.evals.holdout import locked_cases, run_holdout, summarise

ROOT = Path(__file__).resolve().parent.parent


def answer(_: httpx.Request) -> httpx.Response:
    arguments = json.dumps({"outcome": "out_of_scope", "reply": "no", "citations": []})
    call = {"id": "c1", "type": "function", "function": {"name": "respond", "arguments": arguments}}
    message = {"role": "assistant", "content": None, "tool_calls": [call]}
    return httpx.Response(
        200,
        json={
            "id": "x",
            "object": "chat.completion",
            "created": 0,
            "model": "m",
            "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        },
    )


def test_the_cases_match_their_lock() -> None:
    cases, lock = locked_cases(ROOT)
    assert len(cases) == lock["cases"] == 31
    assert not any(c.calibration for c in cases)


def test_the_runner_scores_every_case(tmp_path: Path) -> None:
    for name in ("eval", "data", "policies"):
        shutil.copytree(ROOT / name, tmp_path / name, ignore=shutil.ignore_patterns("generated"))
    generated = ROOT / "data" / "generated"
    if generated.is_dir():
        shutil.copytree(generated, tmp_path / "data" / "generated")

    def make_client(parser: ResponseParser, preparer: MessagePreparer) -> Any:
        return build_client(
            base_url=BASES["gemini"],
            model="m",
            api_key="none",
            transport=httpx.MockTransport(answer),
            response_parser=parser,
            message_preparer=preparer,
        )

    rows, errors = asyncio.run(run_holdout(tmp_path, make_client, "gemini", report=lambda _: None))
    assert errors == []
    assert len(rows) == 31
    assert summarise(rows)["outcome_match"]["count"] == 2
