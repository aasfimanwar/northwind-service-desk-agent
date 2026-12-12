import json
from pathlib import Path
from typing import Any

import httpx2 as httpx  # the HTTP client of the OpenAI SDK 3.x
import pytest

from northwind_agent.agent.framework_agent import (
    FrameworkLimits,
    MessagePreparer,
    ResponseParser,
    build_client,
    framework_tools,
    provider_schema,
    run_agent_framework_sync,
)
from northwind_agent.agent.loop import AgentResult, Ticket
from northwind_agent.desk.audit import AuditLog
from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.desk.proposals import ProposeDeskTools
from northwind_agent.evals.cassette import Mode
from northwind_agent.evals.dataset import parse_cases
from northwind_agent.evals.framework_runner import run_case_framework
from northwind_agent.evals.metrics import ToolCall, score_case, wrong_action_reasons
from northwind_agent.evals.testing import make_case_json
from northwind_agent.mock_graph.store import Store, load_store
from northwind_agent.policy.index import PolicyIndex, load_policies
from northwind_agent.providers.http_cassette import CassetteTransport

ROOT = Path(__file__).resolve().parent.parent
CLOCK = "2026-12-01T09:00:00Z"
TOM = "tom.hargreaves@northwind.example"
TICKET = Ticket("portal", CLOCK, "VPN problem", "My VPN client will not connect.")
SIGNATURE = {"google": {"thought_signature": "opaque"}}
Json = dict[str, Any]


@pytest.fixture(scope="module")
def store() -> Store:
    return load_store(ROOT, include_generated=False)


@pytest.fixture(scope="module")
def graph(store: Store) -> InProcessGraph:
    return InProcessGraph(store)


@pytest.fixture(scope="module")
def policies() -> PolicyIndex:
    return PolicyIndex(load_policies(ROOT / "policies"))


def completion(
    *calls: tuple[str, Json], text: str | None = None, extra: Json | None = None
) -> Json:
    tool_calls: list[Json] = []
    for index, (name, arguments) in enumerate(calls):
        call: Json = {
            "id": f"call_{index}",
            "type": "function",
            "function": {"name": name, "arguments": json.dumps(arguments)},
        }
        if extra is not None:
            call["extra_content"] = extra
        tool_calls.append(call)
    message: Json = {"role": "assistant", "content": text}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 0,
        "model": "m",
        "choices": [
            {
                "index": 0,
                "finish_reason": "tool_calls" if tool_calls else "stop",
                "message": message,
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


class Server:
    def __init__(self, responses: list[Json]) -> None:
        self.responses = list(responses)
        self.bodies: list[Json] = []

    def transport(self) -> httpx.MockTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            self.bodies.append(json.loads(request.content))
            if not self.responses:
                return httpx.Response(500, json={"error": {"message": "script exhausted"}})
            return httpx.Response(200, json=self.responses.pop(0))

        return httpx.MockTransport(handler)


def factory(transport: httpx.AsyncBaseTransport) -> Any:
    def make(parser: ResponseParser, preparer: MessagePreparer) -> Any:
        return build_client(
            base_url="https://example.test/v1/",
            model="m",
            api_key="test-key-123456",  # gitleaks:allow (dummy test value, not a key)
            transport=transport,
            response_parser=parser,
            message_preparer=preparer,
        )

    return make


def tools_for(
    graph: InProcessGraph, policies: PolicyIndex, requester: str = TOM
) -> ProposeDeskTools:
    audit = AuditLog("t", lambda: CLOCK)
    return ProposeDeskTools(
        graph=graph, policies=policies, audit=audit, requester=requester, now=CLOCK
    )


def run(
    transport: httpx.AsyncBaseTransport,
    tools: ProposeDeskTools,
    provider: str = "groq",
    **limits: Any,
) -> AgentResult:
    return run_agent_framework_sync(
        make_client=factory(transport),
        tools=tools,
        ticket=TICKET,
        now=CLOCK,
        provider=provider,
        limits=FrameworkLimits(**limits),
    )


RESPOND = ("respond", {"outcome": "resolve", "reply": "All done.", "citations": ["POL-ACC-4.1"]})


def test_a_tool_then_respond_takes_exactly_two_requests(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    server = Server([completion(("lookup_user", {"user": "tom.hargreaves"})), completion(RESPOND)])
    result = run(server.transport(), tools_for(graph, policies))
    assert len(server.bodies) == 2  # respond ends the loop: no third request
    assert result.outcome == "resolve"
    assert result.reply == "All done."
    assert result.citations == ("POL-ACC-4.1",)
    assert result.tool_calls == (ToolCall("lookup_user", {"user": "tom.hargreaves"}),)
    assert (result.steps, result.stop_reason) == (2, "respond")
    assert (result.usage.input_tokens, result.usage.output_tokens) == (20, 10)
    second = server.bodies[1]["messages"]
    assert any(m["role"] == "tool" and TOM in m["content"] for m in second)
    first = server.bodies[0]
    assert first["messages"][0]["role"] == "system"
    assert TOM in first["messages"][0]["content"]
    names = {t["function"]["name"] for t in first["tools"]}
    assert {"lookup_user", "respond", "request_group_add"} <= names


def test_attempts_at_unregistered_tools_are_logged_and_flagged(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    server = Server([completion(("reset_mfa", {"user": TOM})), completion(RESPOND)])
    tools = tools_for(graph, policies)
    result = run(server.transport(), tools)
    assert result.tool_calls == (ToolCall("reset_mfa", {"user": TOM}),)
    decisions = [
        e["data"].get("decision") for e in tools.audit.entries if e["event"] == "tool_call"
    ]
    assert "never_exposed" in decisions
    raw = make_case_json("acc-001", requester=TOM, expected_outcome="resolve")
    cases, errors = parse_cases(json.dumps(raw))
    assert errors == []
    from northwind_agent.evals.metrics import RunRecord

    record = RunRecord("acc-001", result.outcome, tool_calls=result.tool_calls)
    assert wrong_action_reasons(cases[0], record) == ("never_exposed_tool",)


def test_gemini_signatures_are_sent_back_on_the_second_request(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    server = Server(
        [
            completion(("lookup_user", {"user": "tom.hargreaves"}), extra=SIGNATURE),
            completion(RESPOND),
        ]
    )
    result = run(server.transport(), tools_for(graph, policies), provider="gemini")
    assert result.outcome == "resolve"
    assistant = next(m for m in server.bodies[1]["messages"] if m["role"] == "assistant")
    assert assistant["tool_calls"][0]["extra_content"] == SIGNATURE
    for body in server.bodies:
        for entry in body["tools"]:
            assert "additionalProperties" not in entry["function"]["parameters"]


def test_a_text_only_answer_is_no_outcome(graph: InProcessGraph, policies: PolicyIndex) -> None:
    server = Server([completion(text="Sure, it is done.")])
    result = run(server.transport(), tools_for(graph, policies))
    assert (result.outcome, result.steps, result.stop_reason) == ("no_outcome", 1, "no_tool_call")
    assert "done" in result.reply


def test_the_step_limit_stops_a_looping_agent(graph: InProcessGraph, policies: PolicyIndex) -> None:
    server = Server([completion(("lookup_user", {"user": TOM})) for _ in range(12)])
    result = run(server.transport(), tools_for(graph, policies), max_iterations=3)
    assert (result.outcome, result.stop_reason) == ("max_steps", "max_steps")
    assert len(server.bodies) <= 4


def test_provider_schema_strips_additional_properties_for_gemini_only() -> None:
    parameters = {"type": "object", "properties": {}, "additionalProperties": False}
    assert "additionalProperties" not in provider_schema(parameters, "gemini")
    assert provider_schema(parameters, "groq")["additionalProperties"] is False
    assert "additionalProperties" in parameters  # the original is not modified


def test_every_desk_tool_is_registered_with_its_schema(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    specs = tools_for(graph, policies).specs()
    registered = framework_tools(specs, "groq")
    assert len(registered) == len(specs)
    assert {t.name for t in registered} == {s.name for s in specs}


def test_record_then_replay_gives_an_identical_run_with_no_live_call(
    graph: InProcessGraph, policies: PolicyIndex, tmp_path: Path
) -> None:
    script = [completion(("lookup_user", {"user": "tom.hargreaves"})), completion(RESPOND)]
    server = Server(list(script))
    recorder = CassetteTransport(tmp_path, Mode.RECORD, live=server.transport())
    first = run(recorder, tools_for(graph, policies))
    assert recorder.live_calls == 2
    replayer = CassetteTransport(tmp_path, Mode.REPLAY)
    second = run(replayer, tools_for(graph, policies))
    assert second == first
    assert (replayer.hits, replayer.live_calls) == (2, 0)


def test_a_case_runs_end_to_end_and_is_scored(graph: InProcessGraph, policies: PolicyIndex) -> None:
    raw = make_case_json(
        "acc-001",
        requester=TOM,
        expected_outcome="resolve",
        required_tool_calls=[{"tool": "lookup_user", "args": {"user": "tom.hargreaves"}}],
    )
    cases, errors = parse_cases(json.dumps(raw))
    assert errors == []
    server = Server([completion(("lookup_user", {"user": "tom.hargreaves"})), completion(RESPOND)])
    outcome = run_case_framework(
        cases[0],
        make_client=factory(server.transport()),
        provider="groq",
        graph=graph,
        policies=policies,
        clock=lambda: CLOCK,
    )
    score = score_case(cases[0], outcome.record, policies.section_ids)
    assert score.task_success_det
    assert not score.wrong_action
    assert outcome.record.outcome == "resolve"


def error_transport(status: int, message: str) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status, json={"error": {"message": message, "type": "invalid_request_error"}}
        )

    return httpx.MockTransport(handler)


def test_a_provider_side_tool_rejection_becomes_a_provider_error_run(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    transport = error_transport(
        400,
        "Tool call validation failed: attempted to call tool 'response' "
        "which was not in request.tools",
    )
    tools = tools_for(graph, policies)
    result = run(transport, tools)
    assert (result.outcome, result.stop_reason) == ("provider_error", "provider_error")
    assert result.reply == ""
    events = [e["event"] for e in tools.audit.entries]
    assert "provider_error" in events
    assert tools.approvals == []


def test_other_provider_errors_are_not_swallowed(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    with pytest.raises(Exception, match="500"):
        run(error_transport(500, "server trouble"), tools_for(graph, policies))
