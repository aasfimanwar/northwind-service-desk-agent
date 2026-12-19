"""The web service with the real executor, writer and mock store (only the agent is faked)."""

import json
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from northwind_agent.agent.loop import AgentResult, Ticket
from northwind_agent.desk.approvals import ApprovalRequest
from northwind_agent.desk.audit import AuditLog
from northwind_agent.desk.executor import Executor
from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.desk.graph_writer import InProcessWriter
from northwind_agent.desk.proposals import ProposeDeskTools
from northwind_agent.desk.workflow import ApprovalWorkflow, GroupRoleResolver
from northwind_agent.evals.metrics import ToolCall
from northwind_agent.mock_graph.store import load_store
from northwind_agent.mock_graph.writes import Ledger
from northwind_agent.policy.index import PolicyIndex
from northwind_agent.providers.types import Usage
from northwind_agent.web.app import create_app
from northwind_agent.web.service import AgentRunner, DeskService

ROOT = Path(__file__).resolve().parent.parent
CLOCK = "2026-12-01T09:00:00Z"
JAMIE = "jamie.collins@northwind.example"
OLIVIA = "olivia.grant@northwind.example"
TOM = "tom.hargreaves@northwind.example"
SARAH = "sarah.whitfield@northwind.example"
Json = dict[str, Any]


def runner_for(requester: str, group: str, approver: str) -> AgentRunner:
    def run(tools: ProposeDeskTools, ticket: Ticket) -> AgentResult:
        tools.approvals.append(
            ApprovalRequest(
                request_id="APR-0001",
                action="request_group_add",
                arguments={
                    "group": group,
                    "user": requester,
                    "end_date": None,
                    "justification": "test",
                },
                requested_by=requester,
                approvers=(approver,),
                policy_sections=("POL-ACC-4.1",),
            )
        )
        calls = (ToolCall("lookup_user", {"user": requester}),)
        return AgentResult("resolve", "Submitted.", (), calls, 3, Usage(10, 2), "respond")

    return run


def make_client(runner: AgentRunner) -> tuple[TestClient, AuditLog]:
    store = load_store(ROOT, include_generated=False)
    graph = InProcessGraph(store)
    audit = AuditLog("workflow", lambda: CLOCK)
    workflow = ApprovalWorkflow(audit, GroupRoleResolver(store), lambda: CLOCK)
    ledger = Ledger()
    writer = InProcessWriter(store, ledger, workflow.is_executing)
    executor = Executor(workflow=workflow, reader=graph, writer=writer, audit=audit)
    service = DeskService(
        graph=graph,
        policies=PolicyIndex([]),
        run_agent=runner,
        workflow=workflow,
        executor=executor,
        changes=lambda: list(ledger.entries),
        clock=lambda: CLOCK,
    )
    info = {"mode": "test", "prompt_version": "v1", "model": "m"}
    return TestClient(create_app(service, info)), audit


def submit(client: TestClient, requester: str) -> None:
    response = client.post(
        "/api/tickets", json={"requester": requester, "subject": "Access", "body": "Please."}
    )
    assert response.status_code == 202
    job_id = response.json()["id"]
    for _ in range(200):
        job: Json = client.get(f"/api/tickets/{job_id}").json()
        if job["status"] in ("done", "error"):
            assert job["status"] == "done"
            return
        time.sleep(0.05)
    raise AssertionError("the ticket did not finish")


def statuses(client: TestClient) -> list[str]:
    return [str(a["status"]) for a in client.get("/api/approvals").json()]


def events(audit: AuditLog) -> list[str]:
    return [str(entry["event"]) for entry in audit.entries]


def test_approved_group_add_is_written_through_the_real_executor() -> None:
    client, audit = make_client(runner_for(JAMIE, "SG-Sales-CRM-Users", OLIVIA))
    submit(client, JAMIE)
    approved = client.post("/api/approvals/APR-0001/approve", json={"approver": OLIVIA})
    assert approved.status_code == 200
    assert client.get("/api/changes").json() == []
    ran = client.post("/api/approvals/APR-0001/execute")
    assert ran.status_code == 200
    assert ran.json()["status"] == "executed"
    changes = client.get("/api/changes").json()
    assert len(changes) == 1
    text = json.dumps(changes[0])
    assert "group_member_added" in text
    assert JAMIE in text
    assert "execution_started" in events(audit)
    assert client.post("/api/approvals/APR-0001/execute").status_code == 409
    assert len(client.get("/api/changes").json()) == 1


def test_unapproved_and_wrongly_approved_requests_write_nothing() -> None:
    client, audit = make_client(runner_for(JAMIE, "SG-Sales-CRM-Users", OLIVIA))
    submit(client, JAMIE)
    refused = client.post("/api/approvals/APR-0001/execute")
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "not_approved"
    wrong = client.post("/api/approvals/APR-0001/approve", json={"approver": SARAH})
    assert wrong.status_code == 409
    assert statuses(client) == ["pending"]
    assert client.get("/api/changes").json() == []
    assert "execution_started" not in events(audit)


def test_adding_an_existing_member_fails_and_the_request_stays_retryable() -> None:
    client, audit = make_client(runner_for(TOM, "SG-Eng-Platform-Dev", SARAH))
    submit(client, TOM)
    assert (
        client.post("/api/approvals/APR-0001/approve", json={"approver": SARAH}).status_code == 200
    )
    for _ in range(2):
        failed = client.post("/api/approvals/APR-0001/execute")
        assert failed.status_code == 409
        assert failed.json()["detail"]["code"] == "execution_failed"
        assert statuses(client) == ["approved"]
        assert client.get("/api/changes").json() == []
    assert events(audit).count("execution_failed") == 2
