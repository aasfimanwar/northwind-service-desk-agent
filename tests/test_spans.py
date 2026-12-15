from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from northwind_agent.agent.loop import AgentResult
from northwind_agent.evals.metrics import ToolCall
from northwind_agent.observability.spans import annotate_run_span, annotate_tool_span
from northwind_agent.observability.tracing import make_tracer
from northwind_agent.providers.types import Usage


def test_tool_span_has_decision_and_code_but_not_the_message() -> None:
    memory = InMemorySpanExporter()
    tracer, _ = make_tracer([memory])
    with tracer.start_as_current_span("tool.call") as span:
        annotate_tool_span(
            span,
            {"event": "tool_call", "data": {"decision": "deny", "code": "legal_hold"}},
            {"error": {"code": "legal_hold", "message": "Harry Dunn is on hold"}},
        )
    (finished,) = memory.get_finished_spans()
    assert dict(finished.attributes or {}) == {
        "tool.decision": "deny",
        "tool.error_code": "legal_hold",
    }


def test_tool_span_without_a_decision_uses_the_event_name() -> None:
    memory = InMemorySpanExporter()
    tracer, _ = make_tracer([memory])
    with tracer.start_as_current_span("tool.call") as span:
        annotate_tool_span(span, {"event": "tool_call", "data": {}}, {"ok": True})
    (finished,) = memory.get_finished_spans()
    assert dict(finished.attributes or {}) == {"tool.decision": "tool_call"}


def test_run_span_has_counts_and_no_reply_text() -> None:
    memory = InMemorySpanExporter()
    tracer, _ = make_tracer([memory])
    result = AgentResult(
        "resolve",
        "a reply that must not reach a span",
        ("POL-X-1",),
        (ToolCall("lookup_user", {"user": "a@x.example"}),),
        3,
        Usage(10, 2),
        "respond",
    )
    with tracer.start_as_current_span("agent.run") as span:
        annotate_run_span(span, "acc-01", "access_request", result, 1)
    (finished,) = memory.get_finished_spans()
    attributes = dict(finished.attributes or {})
    assert attributes["agent.steps"] == 3
    assert attributes["agent.tool_calls"] == 1
    assert attributes["gen_ai.usage.input_tokens"] == 10
    assert "a reply that must not reach a span" not in str(list(attributes.values()))
