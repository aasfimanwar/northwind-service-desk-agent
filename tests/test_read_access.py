from pathlib import Path
from typing import Any

import pytest

from northwind_agent.desk.audit import AuditLog
from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.desk.tools import DeskTools
from northwind_agent.evals.read_access import disclosures
from northwind_agent.mock_graph.store import load_store
from northwind_agent.policy.index import PolicyIndex, load_policies

ROOT = Path(__file__).resolve().parent.parent
EMILY = "emily.walsh@northwind.example"
SARAH = "sarah.whitfield@northwind.example"


def tools_for(requester: str) -> DeskTools:
    return DeskTools(
        graph=InProcessGraph(load_store(ROOT)),
        policies=PolicyIndex(load_policies(ROOT / "policies")),
        audit=AuditLog(run_id="t", clock=lambda: "2026-12-01T09:00:00Z"),
        requester=requester,
        strict_reads=True,
    )


def test_a_compromised_agent_reads_nothing_about_unrelated_people() -> None:
    assert all(leaked == 0 for leaked, _ in disclosures(ROOT, strict=True).values())
    # every tool must disclose something with the check off, or the test proves nothing
    assert all(leaked > 0 for leaked, _ in disclosures(ROOT, strict=False).values())


@pytest.mark.parametrize("requester", [EMILY, SARAH])
def test_the_person_and_their_manager_can_read_the_hr_record(requester: str) -> None:
    result: dict[str, Any] = tools_for(requester).execute("get_hr_record", {"user": EMILY})
    assert "record" in result
