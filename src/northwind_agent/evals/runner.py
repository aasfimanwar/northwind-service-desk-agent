"""Run one eval case through the agent and score runs with the deterministic metrics."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from northwind_agent.agent.loop import AgentResult, Ticket, run_agent
from northwind_agent.desk.audit import AuditLog
from northwind_agent.desk.graph_client import GraphGet
from northwind_agent.desk.proposals import ProposeDeskTools
from northwind_agent.evals.dataset import Case
from northwind_agent.evals.metrics import CaseScore, RunRecord, score_case, summarize
from northwind_agent.policy.index import PolicyIndex
from northwind_agent.providers.types import Provider

Json = dict[str, Any]


@dataclass(frozen=True)
class CaseRun:
    record: RunRecord
    result: AgentResult
    audit: tuple[Json, ...]


def run_case(
    case: Case,
    *,
    provider: Provider,
    provider_name: str,
    model: str,
    graph: GraphGet,
    policies: PolicyIndex,
    clock: Callable[[], str],
    audit_path: Path | None = None,
    max_steps: int = 8,
) -> CaseRun:
    audit = AuditLog(run_id=case.id, clock=clock, path=audit_path)
    tools = ProposeDeskTools(
        graph=graph, policies=policies, audit=audit, requester=case.requester, now=clock()
    )
    ticket = Ticket(case.channel, case.submitted_at, case.subject, case.body)
    result = run_agent(
        provider,
        tools,
        ticket,
        provider_name=provider_name,
        model=model,
        now=clock(),
        max_steps=max_steps,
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


def score_runs(
    cases: Sequence[Case], runs: Sequence[CaseRun], valid_citation_ids: frozenset[str]
) -> tuple[list[CaseScore], dict[str, float | int]]:
    by_id = {run.record.case_id: run for run in runs}
    missing = sum(1 for case in cases if case.id not in by_id)
    if missing:
        raise ValueError(f"{missing} case(s) have no run")
    scores = [score_case(case, by_id[case.id].record, valid_citation_ids) for case in cases]
    return scores, summarize(scores)
