import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from northwind_agent.agent.loop import AgentResult, Ticket
from northwind_agent.desk.approvals import ApprovalRequest
from northwind_agent.desk.audit import AuditLog
from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.desk.proposals import ProposeDeskTools
from northwind_agent.desk.workflow import ApprovalWorkflow, GroupRoleResolver
from northwind_agent.evals.metrics import ToolCall
from northwind_agent.mock_graph.store import load_store
from northwind_agent.policy.index import PolicyIndex, load_policies
from northwind_agent.providers.types import Usage
from northwind_agent.web.app import create_app
from northwind_agent.web.service import AgentRunner, DeskService

ROOT = Path(__file__).resolve().parent.parent
CLOCK = "2026-12-01T09:00:00Z"
TOM = "tom.hargreaves@northwind.example"
SARAH = "sarah.whitfield@northwind.example"
RAJ = "raj.patel@northwind.example"
Json = dict[str, Any]


@pytest.fixture(scope="module")
def policies() -> PolicyIndex:
    return PolicyIndex(load_policies(ROOT / "policies"))


class StubExecutor:
    def __init__(self, workflow: ApprovalWorkflow) -> None:
        self._workflow = workflow

    def execute(self, request_id: str) -> Json:
        self._workflow.claim(request_id)
        self._workflow.complete(request_id)
        return {"ran": request_id}


def fake_runner(tools: ProposeDeskTools, ticket: Ticket) -> AgentResult:
    tools.approvals.append(
        ApprovalRequest(
            request_id="APR-0001",
            action="request_group_add",
            arguments={"group": "SG-Eng-Platform-Dev", "user": TOM},
            requested_by=TOM,
            approvers=(SARAH,),
            policy_sections=("POL-ACC-4.2",),
        )
    )
    calls = (ToolCall("lookup_user", {"user": TOM}),)
    return AgentResult("resolve", "Submitted.", ("POL-ACC-4.2",), calls, 3, Usage(10, 2), "respond")


def failing_runner(tools: ProposeDeskTools, ticket: Ticket) -> AgentResult:
    raise RuntimeError("boom")


def make_client(policies: PolicyIndex, runner: AgentRunner = fake_runner) -> TestClient:
    store = load_store(ROOT, include_generated=False)
    workflow = ApprovalWorkflow(
        AuditLog("workflow", lambda: CLOCK), GroupRoleResolver(store), lambda: CLOCK
    )
    service = DeskService(
        graph=InProcessGraph(store),
        policies=policies,
        run_agent=runner,
        workflow=workflow,
        executor=StubExecutor(workflow),
        changes=lambda: [],
        clock=lambda: CLOCK,
    )
    return TestClient(create_app(service, {"mode": "test", "prompt_version": "v1", "model": "m"}))


def submit(client: TestClient) -> Json:
    response = client.post(
        "/api/tickets", json={"requester": TOM, "subject": "Access", "body": "Please add me."}
    )
    assert response.status_code == 202
    job_id = response.json()["id"]
    for _ in range(200):
        job: Json = client.get(f"/api/tickets/{job_id}").json()
        if job["status"] in ("done", "error"):
            return job
        time.sleep(0.05)
    raise AssertionError("the ticket did not finish")


def test_pages_assets_and_headers(policies: PolicyIndex) -> None:
    client = make_client(policies)
    page = client.get("/")
    assert page.status_code == 200
    assert "Northwind" in page.text
    assert "default-src 'none'" in page.headers["content-security-policy"]
    assert client.get("/approver").status_code == 200
    script = client.get("/assets/chat.js")
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]
    assert client.get("/assets/service.py").status_code == 404


def test_an_unexpected_host_is_refused(policies: PolicyIndex) -> None:
    client = make_client(policies)
    assert client.get("/", headers={"host": "evil.example"}).status_code == 400


def test_ticket_becomes_a_pending_approval(policies: PolicyIndex) -> None:
    client = make_client(policies)
    job = submit(client)
    assert job["status"] == "done"
    assert job["outcome"] == "resolve"
    assert job["approval_ids"] == ["APR-0001"]
    (request,) = client.get("/api/approvals").json()
    assert request["status"] == "pending"
    assert request["waiting_for"] == [SARAH]


def test_bad_tickets_are_refused(policies: PolicyIndex) -> None:
    client = make_client(policies)
    unknown = client.post(
        "/api/tickets", json={"requester": "nobody@northwind.example", "subject": "s", "body": "b"}
    )
    assert unknown.status_code == 422
    too_long = client.post(
        "/api/tickets", json={"requester": TOM, "subject": "s" * 201, "body": "b"}
    )
    assert too_long.status_code == 422
    empty = client.post("/api/tickets", json={"requester": TOM, "subject": "", "body": "b"})
    assert empty.status_code == 422


def test_only_a_required_approver_can_approve(policies: PolicyIndex) -> None:
    client = make_client(policies)
    submit(client)
    other = client.post("/api/approvals/APR-0001/approve", json={"approver": RAJ})
    assert other.status_code == 409
    assert other.json()["detail"]["code"] == "not_a_required_approver"
    own = client.post("/api/approvals/APR-0001/approve", json={"approver": TOM})
    assert own.status_code == 409
    assert own.json()["detail"]["code"] == "self_approval"


def test_approve_then_execute_once(policies: PolicyIndex) -> None:
    client = make_client(policies)
    submit(client)
    approved = client.post("/api/approvals/APR-0001/approve", json={"approver": SARAH})
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    ran = client.post("/api/approvals/APR-0001/execute")
    assert ran.status_code == 200
    assert ran.json()["status"] == "executed"
    again = client.post("/api/approvals/APR-0001/execute")
    assert again.status_code == 409


def test_execute_before_approval_is_refused(policies: PolicyIndex) -> None:
    client = make_client(policies)
    submit(client)
    response = client.post("/api/approvals/APR-0001/execute")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "not_approved"


def test_a_rejection_ends_the_request(policies: PolicyIndex) -> None:
    client = make_client(policies)
    submit(client)
    rejected = client.post("/api/approvals/APR-0001/reject", json={"approver": SARAH})
    assert rejected.json()["status"] == "rejected"
    late = client.post("/api/approvals/APR-0001/approve", json={"approver": SARAH})
    assert late.status_code == 409
    assert late.json()["detail"]["code"] == "not_pending"


def test_an_agent_failure_is_reported_not_raised(policies: PolicyIndex) -> None:
    client = make_client(policies, failing_runner)
    job = submit(client)
    assert job["status"] == "error"
    assert "RuntimeError" in job["error"]
    assert client.get("/api/approvals").json() == []


def test_unknown_request_and_ticket_are_404(policies: PolicyIndex) -> None:
    client = make_client(policies)
    assert (
        client.post("/api/approvals/APR-9999/approve", json={"approver": SARAH}).status_code == 404
    )
    assert client.get("/api/tickets/T-9999").status_code == 404


def test_an_approval_row_carries_the_ticket_that_produced_it(policies: PolicyIndex) -> None:
    client = make_client(policies)
    job = submit(client)
    (request,) = client.get("/api/approvals").json()
    assert request["ticket"] == {"id": job["id"], "subject": "Access", "body": "Please add me."}


def test_the_ticket_is_not_part_of_the_recorded_approval_request() -> None:
    request = ApprovalRequest(
        request_id="APR-0001",
        action="request_group_add",
        arguments={"group": "SG-Eng-Platform-Dev", "user": TOM},
        requested_by=TOM,
        approvers=(SARAH,),
        policy_sections=("POL-ACC-4.2",),
    )
    assert "ticket" not in request.to_json()


def test_the_approver_page_labels_an_agent_written_justification(policies: PolicyIndex) -> None:
    script = make_client(policies).get("/assets/approver.js").text
    assert "not checked against the ticket" in script
    assert "r.ticket" in script
