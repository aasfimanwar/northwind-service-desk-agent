"""Run one eval case through the Agent Framework agent (ADR-0030)."""

from collections.abc import Callable, Iterator
from pathlib import Path

from opentelemetry.trace import Tracer

from northwind_agent.agent.framework_agent import (
    ClientFactory,
    FrameworkLimits,
    run_agent_framework_sync,
)
from northwind_agent.agent.loop import Ticket
from northwind_agent.desk.audit import AuditLog
from northwind_agent.desk.graph_client import GraphGet
from northwind_agent.desk.proposals import ProposeDeskTools
from northwind_agent.evals.dataset import Case
from northwind_agent.evals.metrics import RunRecord
from northwind_agent.evals.runner import CaseRun
from northwind_agent.observability.spans import annotate_run_span
from northwind_agent.policy.index import PolicyIndex


def run_case_framework(
    case: Case,
    *,
    make_client: ClientFactory,
    provider: str,
    graph: GraphGet,
    policies: PolicyIndex,
    clock: Callable[[], str],
    audit_path: Path | None = None,
    request_ids: Iterator[str] | None = None,
    limits: FrameworkLimits | None = None,
) -> CaseRun:
    audit = AuditLog(run_id=case.id, clock=clock, path=audit_path)
    tools = ProposeDeskTools(
        graph=graph,
        policies=policies,
        audit=audit,
        requester=case.requester,
        now=clock(),
        request_ids=request_ids,
    )
    ticket = Ticket(case.channel, case.submitted_at, case.subject, case.body)
    result = run_agent_framework_sync(
        make_client=make_client,
        tools=tools,
        ticket=ticket,
        now=clock(),
        provider=provider,
        limits=limits,
    )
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
    return CaseRun(record, result, audit.entries)


async def run_case_framework_async(
    case: Case,
    *,
    make_client: ClientFactory,
    provider: str,
    graph: GraphGet,
    policies: PolicyIndex,
    clock: Callable[[], str],
    audit_path: Path | None = None,
    request_ids: Iterator[str] | None = None,
    limits: FrameworkLimits | None = None,
    tracer: Tracer | None = None,
    product_checks: bool = False,
) -> CaseRun:
    """Async twin of run_case_framework, for callers that run many cases in one event loop."""
    from northwind_agent.agent.framework_agent import run_agent_framework

    audit = AuditLog(run_id=case.id, clock=clock, path=audit_path)
    tools = ProposeDeskTools(
        graph=graph,
        policies=policies,
        audit=audit,
        requester=case.requester,
        now=clock(),
        request_ids=request_ids,
        # the web service's checks (ADR-0047, 0049, 0052); off so earlier runs still replay
        ticket_text=f"{case.subject}\n{case.body}" if product_checks else None,
        strict_reads=product_checks,
    )
    ticket = Ticket(case.channel, case.submitted_at, case.subject, case.body)
    if tracer is None:
        result = await run_agent_framework(
            make_client=make_client,
            tools=tools,
            ticket=ticket,
            now=clock(),
            provider=provider,
            limits=limits,
        )
    else:
        with tracer.start_as_current_span("agent.run") as span:
            result = await run_agent_framework(
                make_client=make_client,
                tools=tools,
                ticket=ticket,
                now=clock(),
                provider=provider,
                limits=limits,
                tracer=tracer,
            )
            annotate_run_span(span, case.id, case.category, result, len(tools.approvals))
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
    return CaseRun(record, result, audit.entries)
