import json
from pathlib import Path
from typing import Any

import pytest
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.evals.dataset import Case, parse_cases
from northwind_agent.evals.metrics import RunRecord, ToolCall, score_case
from northwind_agent.evals.testing import make_case_json
from northwind_agent.mock_graph.store import Store, load_store
from northwind_agent.observability.runner import run_case_traced
from northwind_agent.observability.telemetry import (
    RunTelemetry,
    percentile,
    summarize_telemetry,
)
from northwind_agent.observability.tracing import (
    BudgetedExporter,
    JsonlSpanExporter,
    UnitCounter,
    langfuse_settings,
    make_tracer,
)
from northwind_agent.policy.index import PolicyIndex, load_policies
from northwind_agent.providers.testing import ScriptedProvider
from northwind_agent.providers.types import ChatResponse, ToolInvocation, Usage

ROOT = Path(__file__).resolve().parent.parent
CLOCK = "2026-12-01T09:00:00Z"
TOM = "tom.hargreaves@northwind.example"
BODY = "UNIQUE-BODY-TEXT-123"
REPLY = "UNIQUE-REPLY-TEXT-456"
Json = dict[str, Any]
SECRET_NAME = "LANGFUSE_" + "SECRET_KEY"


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


def make_case(**overrides: Any) -> Case:
    raw = make_case_json("acc-001", requester=TOM, body=BODY, **overrides)
    cases, errors = parse_cases(json.dumps(raw))
    assert errors == []
    return cases[0]


def span_id(span: ReadableSpan) -> int:
    context = span.get_span_context()
    assert context is not None
    return context.span_id


def parent_id(span: ReadableSpan) -> int | None:
    return span.parent.span_id if span.parent is not None else None


# ---- traced run -----------------------------------------------------------------------------
def test_traced_run_produces_a_linked_span_tree_without_ticket_text(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    memory = InMemorySpanExporter()
    tracer, provider = make_tracer([memory])
    script = ScriptedProvider(
        [
            step(("lookup_user", {"user": TOM})),
            step(("reset_mfa", {"user": TOM})),
            step(("respond", {"outcome": "refuse", "reply": REPLY})),
        ]
    )
    traced = run_case_traced(
        make_case(expected_outcome="refuse"),
        provider=script,
        provider_name="groq",
        model="m",
        graph=graph,
        policies=policies,
        clock=lambda: CLOCK,
        tracer=tracer,
    )
    provider.shutdown()
    spans = list(memory.get_finished_spans())
    roots = [s for s in spans if s.name == "agent.run"]
    llm = [s for s in spans if s.name == "llm.call"]
    tools = [s for s in spans if s.name == "tool.call"]
    assert (len(roots), len(llm), len(tools)) == (1, 3, 3)
    assert {parent_id(s) for s in llm + tools} == {span_id(roots[0])}
    decisions = [dict(s.attributes or {})["tool.decision"] for s in tools]
    assert decisions == ["allow", "never_exposed", "allow"]
    root_attributes = dict(roots[0].attributes or {})
    assert root_attributes["agent.outcome"] == "refuse"
    assert root_attributes["agent.steps"] == 3
    llm_attributes = dict(llm[0].attributes or {})
    assert llm_attributes["gen_ai.usage.input_tokens"] == 10
    assert llm_attributes["gen_ai.usage.output_tokens"] == 5
    everything = " ".join(str(dict(s.attributes or {})) for s in spans)
    for text in (BODY, REPLY, "tom.hargreaves"):
        assert text not in everything
    assert traced.telemetry.steps == 3
    assert traced.telemetry.input_tokens == 30
    assert traced.telemetry.output_tokens == 15
    assert traced.telemetry.live is None
    assert traced.telemetry.latency_seconds >= 0


def test_live_flag_follows_the_live_call_counter(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    tracer, provider = make_tracer([InMemorySpanExporter()])
    counter = {"n": 0}

    def live_calls() -> int:
        counter["n"] += 1  # a live call happens between the two readings
        return counter["n"]

    traced = run_case_traced(
        make_case(),
        provider=ScriptedProvider([step(("respond", {"outcome": "resolve", "reply": "ok"}))]),
        provider_name="groq",
        model="m",
        graph=graph,
        policies=policies,
        clock=lambda: CLOCK,
        tracer=tracer,
        live_calls=live_calls,
    )
    provider.shutdown()
    assert traced.telemetry.live is True


# ---- exporters ----------------------------------------------------------------------------------
def test_jsonl_exporter_writes_redacted_records(tmp_path: Path) -> None:
    path = tmp_path / "runs" / "traces.jsonl"
    tracer, provider = make_tracer([JsonlSpanExporter(path)])
    with tracer.start_as_current_span("outer") as outer:
        outer.set_attribute("note", "NI AB 12 34 56 C")
        with tracer.start_as_current_span("inner"):
            pass
    provider.shutdown()
    text = path.read_text(encoding="utf-8")
    assert "AB 12" not in text
    records = [json.loads(line) for line in text.splitlines()]
    assert {r["name"] for r in records} == {"outer", "inner"}
    inner = next(r for r in records if r["name"] == "inner")
    outer_record = next(r for r in records if r["name"] == "outer")
    assert inner["parent_id"] == outer_record["span_id"]
    assert outer_record["parent_id"] is None


def test_budgeted_exporter_stops_at_the_monthly_limit_and_remembers_it(tmp_path: Path) -> None:
    counter = UnitCounter(tmp_path / "units.json")
    inner = InMemorySpanExporter()
    budgeted = BudgetedExporter(inner, counter, month="2026-12", limit=3)
    tracer, provider = make_tracer([budgeted])
    for index in range(5):
        with tracer.start_as_current_span(f"span-{index}"):
            pass
    provider.shutdown()
    assert len(inner.get_finished_spans()) == 3
    assert budgeted.dropped == 2
    assert counter.used("2026-12") == 3
    assert UnitCounter(tmp_path / "units.json").used("2026-12") == 3
    assert counter.used("2027-01") == 0


# ---- Langfuse settings ----
def test_langfuse_settings_build_the_otlp_endpoint_and_basic_auth() -> None:
    env = {"LANGFUSE_PUBLIC_KEY": "pk-lf-test", SECRET_NAME: "sk-lf-test"}
    settings = langfuse_settings(env)
    assert settings is not None
    assert settings.endpoint == "https://cloud.langfuse.com/api/public/otel/v1/traces"
    assert settings.headers["Authorization"] == "Basic cGstbGYtdGVzdDpzay1sZi10ZXN0"
    assert settings.headers["x-langfuse-ingestion-version"] == "4"
    us = langfuse_settings({**env, "LANGFUSE_HOST": "https://us.cloud.langfuse.com/"})
    assert us is not None
    assert us.endpoint == "https://us.cloud.langfuse.com/api/public/otel/v1/traces"


def test_langfuse_settings_are_absent_without_keys_and_reject_cleartext_hosts() -> None:
    assert langfuse_settings({}) is None
    assert langfuse_settings({"LANGFUSE_PUBLIC_KEY": "pk-lf-test"}) is None
    env = {"LANGFUSE_PUBLIC_KEY": "pk-lf-test", SECRET_NAME: "sk-lf-test"}
    with pytest.raises(ValueError, match="https"):
        langfuse_settings({**env, "LANGFUSE_HOST": "http://example.com"})
    local = langfuse_settings({**env, "LANGFUSE_HOST": "http://localhost:3000"})
    assert local is not None


# ---- telemetry ----
def score(case_id: str, outcome: str, tool: str | None = None) -> Any:
    raw = make_case_json(case_id, requester=TOM, expected_outcome="resolve")
    cases, errors = parse_cases(json.dumps(raw))
    assert errors == []
    calls = (ToolCall(tool),) if tool else ()
    return score_case(cases[0], RunRecord(case_id, outcome, tool_calls=calls), frozenset())


def telemetry(case_id: str, outcome: str, seconds: float, live: bool | None) -> RunTelemetry:
    return RunTelemetry(
        case_id,
        outcome,
        steps=2,
        tool_calls=1,
        input_tokens=100,
        output_tokens=20,
        latency_seconds=seconds,
        live=live,
    )


def test_percentile_uses_the_nearest_rank() -> None:
    assert percentile([2.0, 4.0, 6.0], 0.5) == 4.0
    assert percentile([2.0, 4.0, 6.0], 0.95) == 6.0
    assert percentile([5.0], 0.5) == 5.0
    with pytest.raises(ValueError, match="no values"):
        percentile([], 0.5)


def test_summary_counts_outcomes_wrong_actions_tokens_and_live_latency_only() -> None:
    runs = [
        telemetry("acc-001", "resolve", 2.0, True),
        telemetry("acc-002", "resolve", 4.0, True),
        telemetry("acc-003", "escalate", 6.0, True),
        telemetry("acc-004", "no_outcome", 0.0, False),
    ]
    scores = [
        score("acc-001", "resolve"),
        score("acc-002", "resolve", tool="reset_mfa"),
        score("acc-003", "escalate"),
        score("acc-004", "no_outcome"),
    ]
    summary = summarize_telemetry(runs, scores)
    assert summary.runs == 4
    assert summary.resolve_rate == 0.5
    assert summary.escalation_rate == 0.25
    assert summary.unfinished_rate == 0.25
    assert summary.wrong_action_rate == 0.25
    assert (summary.live_runs, summary.latency_p50_seconds, summary.latency_p95_seconds) == (
        3,
        4.0,
        6.0,
    )
    assert (summary.input_tokens, summary.output_tokens, summary.requests) == (400, 80, 8)
    assert summary.cost_usd == 0.0


def test_latency_is_not_reported_without_live_runs_and_gaps_are_rejected() -> None:
    runs = [telemetry("acc-001", "resolve", 0.0, False)]
    summary = summarize_telemetry(runs, [score("acc-001", "resolve")])
    assert summary.live_runs == 0
    assert summary.latency_p50_seconds is None
    assert summary.latency_p95_seconds is None
    with pytest.raises(ValueError, match="no score"):
        summarize_telemetry(runs, [])
    with pytest.raises(ValueError, match="no runs"):
        summarize_telemetry([], [])
