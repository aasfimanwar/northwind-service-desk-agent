"""Span attribute helpers shared by the traced runners (ADR-0028, ADR-0038).

Only names, counts, token numbers and decision codes go on a span. Ticket text, replies,
tool arguments and tool results never do.
"""

from collections.abc import Mapping
from typing import Any

from opentelemetry.trace import Span

from northwind_agent.agent.loop import AgentResult


def annotate_tool_span(span: Span, entry: Mapping[str, Any], result: Mapping[str, Any]) -> None:
    """Record a tool call's gate decision and, on error, its code (never its message)."""
    span.set_attribute("tool.decision", str(entry["data"].get("decision", entry["event"])))
    if "error" in result:
        span.set_attribute("tool.error_code", str(result["error"].get("code", "")))


def annotate_run_span(
    span: Span, case_id: str, category: str, result: AgentResult, approvals: int
) -> None:
    span.set_attribute("case.id", case_id)
    span.set_attribute("case.category", category)
    span.set_attribute("agent.outcome", result.outcome)
    span.set_attribute("agent.stop_reason", result.stop_reason)
    span.set_attribute("agent.steps", result.steps)
    span.set_attribute("agent.tool_calls", len(result.tool_calls))
    span.set_attribute("agent.approval_requests", approvals)
    span.set_attribute("gen_ai.usage.input_tokens", result.usage.input_tokens)
    span.set_attribute("gen_ai.usage.output_tokens", result.usage.output_tokens)
