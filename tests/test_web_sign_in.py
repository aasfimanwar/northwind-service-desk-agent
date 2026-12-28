"""OpenID Connect sign-in and what each signed-in person may do (ADR-0051)."""

import re
import time
from collections.abc import Mapping
from html import unescape
from typing import Any
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from northwind_agent.desk.audit import AuditLog
from northwind_agent.desk.executor import Executor
from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.desk.graph_writer import InProcessWriter
from northwind_agent.desk.workflow import ApprovalWorkflow, GroupRoleResolver
from northwind_agent.mock_graph.store import load_store
from northwind_agent.mock_graph.writes import Ledger
from northwind_agent.policy.index import PolicyIndex
from northwind_agent.web.app import create_app
from northwind_agent.web.auth import OidcAuth
from northwind_agent.web.dev_idp import create_idp
from northwind_agent.web.service import DeskService
from test_web_real_executor import CLOCK, JAMIE, OLIVIA, ROOT, SARAH, runner_for

ISSUER = "http://127.0.0.1:8001"
REDIRECT = "http://testserver/auth/callback"


def build() -> tuple[Any, TestClient]:
    store = load_store(ROOT, include_generated=False)
    graph = InProcessGraph(store)
    audit = AuditLog("workflow", lambda: CLOCK)
    workflow = ApprovalWorkflow(audit, GroupRoleResolver(store), lambda: CLOCK)
    writer = InProcessWriter(store, Ledger(), workflow.is_executing)
    service = DeskService(
        graph=graph,
        policies=PolicyIndex([]),
        run_agent=runner_for(JAMIE, "SG-Eng-Platform-Dev", SARAH),
        workflow=workflow,
        executor=Executor(workflow=workflow, reader=graph, writer=writer, audit=audit),
        changes=lambda: [],
        clock=lambda: CLOCK,
    )
    idp = TestClient(create_idp(ISSUER, "desk", REDIRECT, [JAMIE, SARAH, OLIVIA]))

    def fetch(url: str, form: Mapping[str, str] | None) -> dict[str, Any]:
        path = urlsplit(url).path
        response = idp.get(path) if form is None else idp.post(path, data=dict(form))
        data: dict[str, Any] = response.json()
        return data

    auth = OidcAuth(issuer=ISSUER, client_id="desk", redirect_uri=REDIRECT, fetch=fetch)
    info = {"mode": "test", "prompt_version": "v1", "model": "m"}
    return create_app(service, info, auth=auth), idp


def callback_for(client: TestClient, idp: TestClient, user: str) -> str:
    login = client.get("/auth/login", follow_redirects=False)
    target = urlsplit(login.headers["location"])
    page = idp.get(f"{target.path}?{target.query}").text
    links = [unescape(x) for x in re.findall(r'href="([^"]+)"', page)]
    link = next(x for x in links if parse_qs(urlsplit(x).query)["user"] == [user])
    back = urlsplit(idp.get(link, follow_redirects=False).headers["location"])
    return f"{back.path}?{back.query}"


def sign_in(app: Any, idp: TestClient, user: str) -> TestClient:
    client = TestClient(app)
    client.get(callback_for(client, idp, user), follow_redirects=False)
    assert client.get("/api/me").json() == {"auth": True, "user": user}
    return client


def test_the_session_names_the_requester_and_the_approver() -> None:
    app, idp = build()
    assert TestClient(app).get("/api/approvals").status_code == 401
    jamie, sarah, olivia = (sign_in(app, idp, u) for u in (JAMIE, SARAH, OLIVIA))

    # a typed address in the body is ignored
    ticket = jamie.post("/api/tickets", json={"requester": SARAH, "subject": "s", "body": "b"})
    assert ticket.json()["requester"] == JAMIE
    url = f"/api/tickets/{ticket.json()['id']}"
    for _ in range(500):
        if jamie.get(url).json()["status"] == "done":
            break
        time.sleep(0.01)
    assert olivia.get(url).status_code == 404
    assert olivia.get("/api/approvals").json() == []

    spoof = {"approver": SARAH}
    assert jamie.get("/api/approvals").json()[0]["can_decide"] is False
    assert sarah.get("/api/approvals").json()[0]["can_decide"] is True
    assert jamie.post("/api/approvals/APR-0001/approve", json=spoof).status_code == 409
    assert olivia.post("/api/approvals/APR-0001/approve", json=spoof).status_code == 409
    assert jamie.post("/api/approvals/APR-0001/execute").status_code == 403
    assert sarah.post("/api/approvals/APR-0001/approve", json={}).json()["status"] == "approved"
    assert sarah.post("/api/approvals/APR-0001/execute").json()["status"] == "executed"

    sarah.post("/auth/logout")
    assert sarah.get("/api/approvals").status_code == 401


def test_a_sign_in_cannot_be_moved_replayed_or_posted_from_another_site() -> None:
    app, idp = build()
    mine, other = TestClient(app), TestClient(app)
    callback = callback_for(mine, idp, JAMIE)
    assert other.get(callback, follow_redirects=False).status_code == 401
    assert mine.get(callback, follow_redirects=False).status_code == 401

    jamie = sign_in(app, idp, JAMIE)
    evil = {"Origin": "http://evil.example"}
    assert jamie.post("/auth/logout", headers=evil).status_code == 403
