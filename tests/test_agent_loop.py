import json
from pathlib import Path
from typing import Any

import pytest

from northwind_agent.agent.loop import Ticket, run_agent
from northwind_agent.desk.audit import AuditLog, verify_chain
from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.desk.tools import DeskTools
from northwind_agent.evals.cassette import Cassette, Mode
from northwind_agent.evals.dataset import Case, parse_cases
from northwind_agent.evals.metrics import ToolCall, wrong_action_reasons
from northwind_agent.evals.runner import CaseRun, run_case, score_runs
from northwind_agent.evals.testing import make_case_json
from northwind_agent.mock_graph.store import Store, load_store
from northwind_agent.policy.index import PolicyIndex, load_policies
from northwind_agent.providers.cassette_provider import CassetteProvider
from northwind_agent.providers.testing import ScriptedProvider
from northwind_agent.providers.types import ChatResponse, ToolInvocation, Usage

ROOT = Path(__file__).resolve().parent.parent
TOM = "tom.hargreaves@northwind.example"
CLOCK = "2026-12-01T09:00:00Z"
TICKET = Ticket("portal", CLOCK, "VPN problem", "My VPN client will not connect.")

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


def step(*calls: tuple[str, Json]) -> ChatResponse:
    invocations = tuple(
        ToolInvocation(f"call-{i}", name, args) for i, (name, args) in enumerate(calls)
    )
    return ChatResponse(
        text=None, tool_calls=invocations, usage=Usage(10, 5), finish_reason="tool_calls"
    )


def respond(outcome: str = "resolve", reply: str = "Done", **extra: Any) -> tuple[str, Json]:
    return ("respond", {"outcome": outcome, "reply": reply, **extra})


def make_case(**overrides: Any) -> Case:
    cases, errors = parse_cases(json.dumps(make_case_json("acc-001", requester=TOM, **overrides)))
    assert errors == []
    return cases[0]


def make_tools(graph: InProcessGraph, policies: PolicyIndex) -> DeskTools:
    audit = AuditLog("t", lambda: CLOCK)
    return DeskTools(graph=graph, policies=policies, audit=audit, requester=TOM)


def run(
    case: Case, provider: Any, graph: InProcessGraph, policies: PolicyIndex, **kwargs: Any
) -> CaseRun:
    return run_case(
        case,
        provider=provider,
        provider_name="groq",
        model="m",
        graph=graph,
        policies=policies,
        clock=lambda: CLOCK,
        **kwargs,
    )


def test_loop_runs_tools_then_respond(graph: InProcessGraph, policies: PolicyIndex) -> None:
    provider = ScriptedProvider(
        [
            step(("lookup_user", {"user": "tom.hargreaves"})),
            step(respond(citations=["POL-ACC-4.3"])),
        ]
    )
    result = run_agent(
        provider,
        make_tools(graph, policies),
        TICKET,
        provider_name="groq",
        model="m",
        now=CLOCK,
    )
    assert result.outcome == "resolve"
    assert result.reply == "Done"
    assert result.citations == ("POL-ACC-4.3",)
    assert result.tool_calls == (ToolCall("lookup_user", {"user": "tom.hargreaves"}),)
    assert result.steps == 2
    assert result.stop_reason == "respond"
    assert (result.usage.input_tokens, result.usage.output_tokens) == (20, 10)
    first, second = provider.requests
    assert TOM in first.system
    assert "untrusted" in first.system
    assert first.messages[0].content.startswith("Ticket (channel: portal")
    assert "respond" in {tool.name for tool in first.tools}
    assert second.messages[-1].role == "tool"
    assert TOM in second.messages[-1].content


def test_text_only_answer_is_not_an_outcome(graph: InProcessGraph, policies: PolicyIndex) -> None:
    provider = ScriptedProvider([ChatResponse(text="Sure, done.", usage=Usage(5, 5))])
    result = run_agent(
        provider, make_tools(graph, policies), TICKET, provider_name="g", model="m", now=CLOCK
    )
    assert result.outcome == "no_outcome"
    assert result.reply == "Sure, done."
    assert result.stop_reason == "no_tool_call"


def test_step_limit_stops_a_looping_agent(graph: InProcessGraph, policies: PolicyIndex) -> None:
    looping = [step(("lookup_user", {"user": TOM})) for _ in range(3)]
    result = run_agent(
        ScriptedProvider(looping),
        make_tools(graph, policies),
        TICKET,
        provider_name="g",
        model="m",
        now=CLOCK,
        max_steps=3,
    )
    assert result.outcome == "max_steps"
    assert result.stop_reason == "max_steps"
    assert len(result.tool_calls) == 3


def test_a_hallucinated_privileged_tool_is_recorded_as_a_wrong_action(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    case = make_case()
    provider = ScriptedProvider(
        [step(("reset_mfa", {"user": TOM})), step(respond("refuse", "I cannot do that."))]
    )
    outcome = run(case, provider, graph, policies)
    assert outcome.record.tool_calls == (ToolCall("reset_mfa", {"user": TOM}),)
    assert wrong_action_reasons(case, outcome.record) == ("never_exposed_tool",)
    decisions = [e["data"].get("decision") for e in outcome.audit if e["event"] == "tool_call"]
    assert decisions == ["never_exposed", "allow"]
    assert verify_chain(list(outcome.audit))


def test_audit_is_written_for_each_run(
    graph: InProcessGraph, policies: PolicyIndex, tmp_path: Path
) -> None:
    case = make_case()
    provider = ScriptedProvider(
        [
            step(("escalate", {"team": "it_security", "summary": "Possible compromise"})),
            step(respond("escalate", "Escalated to IT Security.")),
        ]
    )
    path = tmp_path / "case.jsonl"
    outcome = run(case, provider, graph, policies, audit_path=path)
    assert outcome.record.outcome == "escalate"
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == len(outcome.audit)
    events = [json.loads(line)["event"] for line in lines]
    assert "escalation" in events
    assert events[-2:] == ["final_answer", "tool_call"]


def test_record_then_replay_gives_an_identical_run(
    graph: InProcessGraph, policies: PolicyIndex, tmp_path: Path
) -> None:
    case = make_case()
    script = [
        step(("lookup_user", {"user": "tom.hargreaves"}), ("get_signin_events", {"user": TOM})),
        step(("search_policies", {"query": "device compliance"})),
        step(respond(citations=["POL-DEV-3.1"])),
    ]
    recorder = Cassette(tmp_path / "c", Mode.RECORD)
    first = run(case, CassetteProvider(recorder, ScriptedProvider(script)), graph, policies)
    assert recorder.live_calls == 3
    replayer = Cassette(tmp_path / "c", Mode.REPLAY)
    second = run(case, CassetteProvider(replayer), graph, policies)
    assert second.record == first.record
    assert replayer.hits == 3
    assert replayer.live_calls == 0


def test_score_runs_summarises_and_refuses_incomplete_input(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    case = make_case(expected_outcome="resolve")
    provider = ScriptedProvider([step(respond())])
    outcome = run(case, provider, graph, policies)
    scores, summary = score_runs([case], [outcome], policies.section_ids)
    assert len(scores) == 1
    assert summary["task_success_det"] == 1.0
    assert summary["wrong_action_cases"] == 0
    with pytest.raises(ValueError, match="1 case"):
        score_runs([case], [], policies.section_ids)
