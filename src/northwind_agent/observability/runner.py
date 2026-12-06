"""Run one eval case with tracing and telemetry (ADR-0028).

Same flow as evals.runner.run_case, with spans around the run, each model call and each tool
call. The small duplication is deliberate: it avoids patching the untraced runner.
"""

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from opentelemetry.trace import Tracer

from northwind_agent.agent.loop import Ticket, run_agent
from northwind_agent.desk.audit import AuditLog
from northwind_agent.desk.graph_client import GraphGet
from northwind_agent.evals.dataset import Case
from northwind_agent.evals.metrics import RunRecord
from northwind_agent.evals.runner import CaseRun
from northwind_agent.observability.instrumentation import TracedProposeDeskTools, TracingProvider
from northwind_agent.observability.telemetry import RunTelemetry
from northwind_agent.policy.index import PolicyIndex
from northwind_agent.providers.types import Provider


@dataclass(frozen=True)
class TracedRun:
    run: CaseRun
    telemetry: RunTelemetry


def run_case_traced(
    case: Case,
    *,
    provider: Provider,
    provider_name: str,
    model: str,
    graph: GraphGet,
    policies: PolicyIndex,
    clock: Callable[[], str],
    tracer: Tracer,
    request_ids: Iterator[str] | None = None,
    live_calls: Callable[[], int] | None = None,
    audit_path: Path | None = None,
    max_steps: int = 8,
) -> TracedRun:
    audit = AuditLog(run_id=case.id, clock=clock, path=audit_path)
    tools = TracedProposeDeskTools(
        tracer=tracer,
        graph=graph,
        policies=policies,
        audit=audit,
        requester=case.requester,
        now=clock(),
        request_ids=request_ids,
    )
    ticket = Ticket(case.channel, case.submitted_at, case.subject, case.body)
    calls_before = live_calls() if live_calls is not None else 0
    started = time.perf_counter()
    with tracer.start_as_current_span("agent.run") as span:
        span.set_attribute("case.id", case.id)
        span.set_attribute("case.category", case.category)
        result = run_agent(
            TracingProvider(provider, tracer),
            tools,
            ticket,
            provider_name=provider_name,
            model=model,
            now=clock(),
            max_steps=max_steps,
        )
        span.set_attribute("agent.outcome", result.outcome)
        span.set_attribute("agent.stop_reason", result.stop_reason)
        span.set_attribute("agent.steps", result.steps)
        span.set_attribute("agent.tool_calls", len(result.tool_calls))
        span.set_attribute("agent.approval_requests", len(tools.approvals))
    latency = time.perf_counter() - started
    live = None if live_calls is None else live_calls() > calls_before
    approvers = tuple(
        dict.fromkeys(approver for request in tools.approvals for approver in request.approvers)
    )
    record = RunRecord(
        case_id=case.id,
        outcome=result.outcome,
        tool_calls=result.tool_calls,
        approvers=approvers,
        citations=result.citations,
        reply=result.reply,
    )
    telemetry = RunTelemetry(
        case_id=case.id,
        outcome=result.outcome,
        steps=result.steps,
        tool_calls=len(result.tool_calls),
        input_tokens=result.usage.input_tokens,
        output_tokens=result.usage.output_tokens,
        latency_seconds=latency,
        live=live,
    )
    return TracedRun(CaseRun(record, result, audit.entries), telemetry)
