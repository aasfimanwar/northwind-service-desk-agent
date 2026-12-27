"""State and orchestration for the demo web UI (ADR-0039). No HTTP code lives here.

This is the human side of the desk. It runs the agent on a submitted ticket, hands the agent's
approval requests to the approval workflow, records human decisions and runs approved changes
through the executor. The agent never receives the workflow, the executor or the writer.
"""

import itertools
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from northwind_agent.agent.loop import AgentResult, Ticket
from northwind_agent.desk.approvals import ApprovalRequest
from northwind_agent.desk.audit import AuditLog
from northwind_agent.desk.graph_client import GraphGet
from northwind_agent.desk.proposals import ProposeDeskTools
from northwind_agent.desk.workflow import ApprovalWorkflow, WorkflowError
from northwind_agent.policy.index import PolicyIndex

Json = dict[str, Any]
AgentRunner = Callable[[ProposeDeskTools, Ticket], AgentResult]
MAX_SUBJECT = 200
MAX_BODY = 4000
MAX_WAITING = 10


class ExecutorLike(Protocol):
    def execute(self, request_id: str) -> Json: ...


def _identity(text: str) -> str:
    return text


@dataclass
class TicketJob:
    id: str
    requester: str
    subject: str
    body: str
    status: str = "queued"
    outcome: str = ""
    reply: str = ""
    citations: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    steps: int = 0
    approval_ids: list[str] = field(default_factory=list)
    error: str = ""

    def to_json(self) -> Json:
        return {
            "id": self.id,
            "status": self.status,
            "requester": self.requester,
            "subject": self.subject,
            "outcome": self.outcome,
            "reply": self.reply,
            "citations": list(self.citations),
            "tools": list(self.tools),
            "steps": self.steps,
            "approval_ids": list(self.approval_ids),
            "error": self.error,
        }


class DeskService:
    def __init__(
        self,
        *,
        graph: GraphGet,
        policies: PolicyIndex,
        run_agent: AgentRunner,
        workflow: ApprovalWorkflow,
        executor: ExecutorLike,
        changes: Callable[[], list[Json]],
        clock: Callable[[], str],
        audit_dir: Path | None = None,
        scrub: Callable[[str], str] = _identity,
        request_ids: Iterator[str] | None = None,
    ) -> None:
        self._graph = graph
        self._policies = policies
        self._run_agent = run_agent
        self._workflow = workflow
        self._executor = executor
        self._changes = changes
        self._clock = clock
        self._audit_dir = audit_dir
        self._scrub = scrub
        if request_ids is None:
            request_ids = (f"APR-{n:04d}" for n in itertools.count(1))
        self._request_ids = request_ids
        self._job_numbers = itertools.count(1)
        self._jobs: dict[str, TicketJob] = {}
        self._requests: dict[str, ApprovalRequest] = {}
        self._state_lock = threading.Lock()
        self._run_lock = threading.Lock()

    # ---- tickets ---------------------------------------------------------------------------
    def submit_ticket(self, requester: str, subject: str, body: str) -> Json:
        requester, subject, body = requester.strip().casefold(), subject.strip(), body.strip()
        if not requester or not subject or not body:
            raise ValueError("The requester, the subject and the message are all required.")
        if len(subject) > MAX_SUBJECT or len(body) > MAX_BODY:
            raise ValueError("The subject or the message is too long.")
        if not self._requester_exists(requester):
            raise ValueError("The requester is not a known user.")
        with self._state_lock:
            waiting = sum(1 for j in self._jobs.values() if j.status in ("queued", "running"))
            if waiting >= MAX_WAITING:
                raise ValueError("Too many tickets are waiting; try again shortly.")
            job = TicketJob(f"T-{next(self._job_numbers):04d}", requester, subject, body)
            self._jobs[job.id] = job
            snapshot = job.to_json()
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return snapshot

    def get_ticket(self, job_id: str) -> Json | None:
        with self._state_lock:
            job = self._jobs.get(job_id)
            return None if job is None else job.to_json()

    def _requester_exists(self, upn: str) -> bool:
        safe = upn.replace("'", "''")
        status, body = self._graph.get(
            "/v1.0/users", {"$filter": f"userPrincipalName eq '{safe}'", "$top": "1"}
        )
        return status == 200 and bool(body.get("value"))

    def _audit_path(self, job_id: str) -> Path | None:
        return None if self._audit_dir is None else self._audit_dir / f"{job_id}.jsonl"

    def _run(self, job: TicketJob) -> None:
        with self._run_lock:
            with self._state_lock:
                job.status = "running"
            try:
                audit = AuditLog(run_id=job.id, clock=self._clock, path=self._audit_path(job.id))
                tools = ProposeDeskTools(
                    graph=self._graph,
                    policies=self._policies,
                    audit=audit,
                    requester=job.requester,
                    now=self._clock(),
                    request_ids=self._request_ids,
                    ticket_text=f"{job.subject}\n{job.body}",
                    strict_reads=True,
                )
                ticket = Ticket("web", self._clock(), job.subject, job.body)
                result = self._run_agent(tools, ticket)
                with self._state_lock:
                    for request in tools.approvals:
                        self._workflow.submit(request)
                        self._requests[request.request_id] = request
                        job.approval_ids.append(request.request_id)
                    job.outcome = result.outcome
                    job.reply = result.reply
                    job.citations = list(result.citations)
                    job.tools = [call.tool for call in result.tool_calls]
                    job.steps = result.steps
                    job.status = "done"
            except Exception as exc:
                with self._state_lock:
                    job.error = self._scrub(f"{type(exc).__name__}: {exc}")[:300]
                    job.status = "error"

    # ---- approvals -------------------------------------------------------------------------
    def list_requests(self) -> list[Json]:
        with self._state_lock:
            rows: list[Json] = []
            by_request = {rid: job for job in self._jobs.values() for rid in job.approval_ids}
            for request in self._requests.values():
                approvals = self._workflow.approvals(request.request_id)
                approved = [a for a in approvals if a.decision == "approved"]
                waiting = [
                    r for r in request.approvers if not any(r in a.satisfies for a in approved)
                ]
                rows.append(
                    {
                        **request.to_json(),
                        "status": self._workflow.status(request.request_id),
                        "approvals": [
                            {
                                "approver": a.approver,
                                "decision": a.decision,
                                "comment": str(getattr(a, "comment", "")),
                            }
                            for a in approvals
                        ],
                        "waiting_for": waiting,
                        "ticket": self._ticket_view(by_request.get(request.request_id)),
                    }
                )
            return rows

    def decide(self, request_id: str, approver: str, decision: str, comment: str) -> Json:
        approver = approver.strip().casefold()
        if not approver:
            raise ValueError("The approver is required.")
        with self._state_lock:
            self._known(request_id)
            if decision == "approve":
                self._workflow.approve(request_id, approver, comment=comment.strip())
            elif decision == "reject":
                self._workflow.reject(request_id, approver, comment=comment.strip())
            else:
                raise ValueError("Unknown decision.")
            return {"request_id": request_id, "status": self._workflow.status(request_id)}

    def execute(self, request_id: str) -> Json:
        with self._state_lock:
            self._known(request_id)
            result = self._executor.execute(request_id)
            return {
                "request_id": request_id,
                "status": self._workflow.status(request_id),
                "result": result,
            }

    def changes(self) -> list[Json]:
        with self._state_lock:
            return [dict(entry) for entry in self._changes()]

    def _known(self, request_id: str) -> None:
        if request_id not in self._requests:
            raise WorkflowError("unknown_request", "There is no such approval request.")

    def _ticket_view(self, job: TicketJob | None) -> Json | None:
        if job is None:
            return None
        return {
            "id": job.id,
            "subject": self._scrub(job.subject),
            "body": self._scrub(job.body),
        }
