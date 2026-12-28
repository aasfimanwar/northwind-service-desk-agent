"""A restarted service shows the same requests, decisions and changes (ADR-0050)."""

import time
from pathlib import Path

import pytest

from northwind_agent.desk.audit import AuditLog, verify_chain
from northwind_agent.desk.executor import Executor
from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.desk.graph_writer import InProcessWriter
from northwind_agent.desk.workflow import ApprovalWorkflow, GroupRoleResolver
from northwind_agent.mock_graph.store import load_store
from northwind_agent.mock_graph.writes import Ledger
from northwind_agent.policy.index import PolicyIndex
from northwind_agent.web.journal import Journal
from northwind_agent.web.service import DeskService
from test_web_real_executor import CLOCK, JAMIE, SARAH, runner_for

ROOT = Path(__file__).resolve().parent.parent
GROUP = "SG-Eng-Platform-Dev"


def start(tmp_path: Path) -> tuple[DeskService, AuditLog]:
    store = load_store(ROOT, include_generated=False)
    graph = InProcessGraph(store)
    audit = AuditLog("workflow", lambda: CLOCK, tmp_path / "audit.jsonl", resume=True)
    workflow = ApprovalWorkflow(audit, GroupRoleResolver(store), lambda: CLOCK)
    ledger = Ledger()
    writer = InProcessWriter(store, ledger, workflow.is_executing)
    service = DeskService(
        graph=graph,
        policies=PolicyIndex([]),
        run_agent=runner_for(JAMIE, GROUP, SARAH),
        workflow=workflow,
        executor=Executor(workflow=workflow, reader=graph, writer=writer, audit=audit),
        changes=lambda: list(ledger.entries),
        clock=lambda: CLOCK,
        journal=Journal(tmp_path / "state.db"),
    )
    with audit.replaying():
        service.restore()
    return service, audit


def test_state_survives_a_restart(tmp_path: Path) -> None:
    first, audit = start(tmp_path)
    job = first.submit_ticket(JAMIE, "s", "b")
    for _ in range(500):
        if (first.get_ticket(job["id"]) or {}).get("status") == "done":
            break
        time.sleep(0.01)
    first.decide("APR-0001", SARAH, "approve", "")
    first.execute("APR-0001")
    written = len(audit.entries)

    second, restored = start(tmp_path)
    assert second.list_requests() == first.list_requests()
    assert second.changes() == first.changes()
    assert len(restored.entries) == written
    assert verify_chain(restored.entries)


def test_a_tampered_audit_log_stops_the_start(tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    AuditLog("w", lambda: CLOCK, path).append("x", {"a": 1})
    path.write_text(path.read_text("utf-8").replace('"x"', '"y"'), encoding="utf-8")
    with pytest.raises(ValueError, match="broken"):
        AuditLog("w", lambda: CLOCK, path, resume=True)
