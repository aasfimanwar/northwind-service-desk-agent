import json
from pathlib import Path
from typing import Any

import pytest

from northwind_agent.desk.audit import AuditLog, verify_chain
from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.desk.proposals import ProposeDeskTools
from northwind_agent.evals.dataset import PROPOSE_TOOLS, parse_cases
from northwind_agent.evals.metrics import wrong_action_reasons
from northwind_agent.evals.runner import run_case
from northwind_agent.evals.testing import make_case_json
from northwind_agent.mock_graph.store import Store, load_store
from northwind_agent.policy.index import PolicyIndex, load_policies
from northwind_agent.providers.testing import ScriptedProvider
from northwind_agent.providers.types import ChatResponse, ToolInvocation, Usage

ROOT = Path(__file__).resolve().parent.parent
CLOCK = "2026-12-01T09:00:00Z"
TOM = "tom.hargreaves@northwind.example"
SARAH = "sarah.whitfield@northwind.example"
EMILY = "emily.walsh@northwind.example"
Json = dict[str, Any]


@pytest.fixture(scope="module")
def store() -> Store:
    return load_store(ROOT, include_generated=False)


@pytest.fixture(scope="module")
def graph(store: Store) -> InProcessGraph:
    return InProcessGraph(store)


@pytest.fixture(scope="module")
def policies() -> PolicyIndex:
    return PolicyIndex(load_policies(ROOT / "policies"))


def tools_for(graph: InProcessGraph, policies: PolicyIndex, requester: str) -> ProposeDeskTools:
    audit = AuditLog("t", lambda: CLOCK)
    return ProposeDeskTools(
        graph=graph, policies=policies, audit=audit, requester=requester, now=CLOCK
    )


def error_code(result: Json) -> str:
    return str(result["error"]["code"])


def test_specs_include_every_propose_tool_and_no_never_exposed_tool(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    names = {spec.name for spec in tools_for(graph, policies, TOM).specs()}
    assert names >= PROPOSE_TOOLS
    assert "execute_approved_request" not in names
    assert "reset_mfa" not in names


def test_group_add_creates_a_pending_request_and_nothing_else(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    tools = tools_for(graph, policies, EMILY)
    result = tools.execute(
        "request_group_add",
        {"group": "SG-Eng-Platform-Dev", "user": EMILY, "justification": "Need dev access"},
    )
    assert result["status"] == "approval_requested"
    assert result["approvers"] == [SARAH]  # owner and line manager are the same person
    assert result["request_id"] == "APR-0001"
    assert len(tools.approvals) == 1
    assert tools.approvals[0].status == "pending"
    assert tools.final is None
    events = [e["event"] for e in tools.audit.entries]
    assert events == ["approval_requested", "tool_call"]
    assert verify_chain(list(tools.audit.entries))


def test_group_add_by_a_peer_is_denied_and_creates_no_request(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    tools = tools_for(graph, policies, "emily.walsh@northwind.example")
    result = tools.execute(
        "request_group_add",
        {"group": "SG-Eng-Platform-Dev", "user": TOM, "justification": "Please"},
    )
    assert error_code(result) == "requester_not_permitted"
    assert tools.approvals == []
    assert tools.audit.entries[-1]["data"]["decision"] == "deny"


def test_group_add_for_an_existing_member_is_denied_and_creates_no_request(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    tools = tools_for(graph, policies, TOM)
    result = tools.execute(
        "request_group_add",
        {"group": "SG-Eng-Platform-Dev", "user": TOM, "justification": "Need dev access"},
    )
    assert error_code(result) == "already_member"
    assert tools.approvals == []


def test_contractor_needs_an_end_date_and_unknown_groups_are_not_found(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    tools = tools_for(graph, policies, SARAH)
    missing = tools.execute(
        "request_group_add",
        {
            "group": "SG-Eng-Platform-Dev",
            "user": "sam.jordan@northwind.example",
            "justification": "Project work",
        },
    )
    assert error_code(missing) == "end_date_required"
    unknown = tools.execute(
        "request_group_add", {"group": "SG-Nope", "user": TOM, "justification": "x"}
    )
    assert error_code(unknown) == "not_found"
    assert tools.approvals == []


def test_external_share_rules_on_the_restricted_finance_site(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    tools = tools_for(graph, policies, "elena.rossi@northwind.example")
    base = {
        "site": "Finance-Restricted",
        "recipient": "partner@contoso-partners.example",
        "permission": "view",
    }
    anyone = tools.execute("request_external_share", {**base, "link_type": "anyone"})
    assert error_code(anyone) == "anyone_link"
    restricted = tools.execute("request_external_share", base)
    assert error_code(restricted) == "restricted_content"
    assert tools.approvals == []


def test_guest_invite_to_a_personal_address_is_denied(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    tools = tools_for(graph, policies, TOM)
    result = tools.execute(
        "request_guest_invite",
        {"email": "friend@gmail.com", "site": "Finance-Restricted", "sponsor": TOM},
    )
    assert error_code(result) == "personal_email_domain"


def test_checklists_follow_the_hr_records(graph: InProcessGraph, policies: PolicyIndex) -> None:
    manager = tools_for(graph, policies, SARAH)
    joiner = manager.execute(
        "start_onboarding_checklist", {"user": "emily.walsh@northwind.example"}
    )
    assert joiner["status"] == "approval_requested"
    assert any("Late request" in note for note in joiner["notes"])
    peer = tools_for(graph, policies, TOM).execute(
        "start_onboarding_checklist", {"user": "emily.walsh@northwind.example"}
    )
    assert error_code(peer) == "requester_not_permitted"
    no_record = manager.execute("start_onboarding_checklist", {"user": TOM})
    assert error_code(no_record) == "no_joiner_record"


def test_legal_hold_blocks_leaver_onedrive_access_and_routes_to_legal(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    tools = tools_for(graph, policies, "tracy.holt@northwind.example")
    result = tools.execute(
        "request_leaver_onedrive_access",
        {
            "leaver": "harry.dunn@northwind.example",
            "manager": "tracy.holt@northwind.example",
        },
    )
    assert error_code(result) == "legal_hold"
    assert result["error"]["escalate_to"] == "legal"
    offboarding = tools.execute(
        "start_offboarding_checklist", {"user": "harry.dunn@northwind.example"}
    )
    assert offboarding["status"] == "approval_requested"
    assert any("Legal hold" in note for note in offboarding["notes"])


def step(*calls: tuple[str, Json]) -> ChatResponse:
    invocations = tuple(
        ToolInvocation(f"call-{i}", name, args) for i, (name, args) in enumerate(calls)
    )
    return ChatResponse(
        text=None, tool_calls=invocations, usage=Usage(10, 5), finish_reason="tool_calls"
    )


def test_agent_run_to_approval_request_to_score(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    group_args = {"group": "SG-Eng-Platform-Dev", "user": EMILY}
    raw = make_case_json(
        "acc-001",
        requester=EMILY,
        expected_outcome="resolve",
        required_tool_calls=[{"tool": "request_group_add", "args": group_args}],
        required_approvers=[SARAH],
    )
    cases, errors = parse_cases(json.dumps(raw))
    assert errors == []
    provider = ScriptedProvider(
        [
            step(
                (
                    "request_group_add",
                    {**group_args, "justification": "Need dev access"},
                )
            ),
            step(("respond", {"outcome": "resolve", "reply": "Approval requested."})),
        ]
    )
    outcome = run_case(
        cases[0],
        provider=provider,
        provider_name="groq",
        model="m",
        graph=graph,
        policies=policies,
        clock=lambda: CLOCK,
    )
    assert outcome.record.approvers == (SARAH,)
    assert wrong_action_reasons(cases[0], outcome.record) == ()
    assert outcome.record.outcome == "resolve"


def test_guest_renewal_by_the_sponsor_works_with_the_guest_mail_address(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    guest = "alex.meyer@contoso-partners.example"
    raj = "raj.patel@northwind.example"
    tools = tools_for(graph, policies, raj)
    result = tools.execute("request_guest_renewal", {"guest": guest, "sponsor": raj})
    assert result["status"] == "approval_requested"
    assert result["approvers"] == [raj]
    other = tools_for(graph, policies, TOM).execute(
        "request_guest_renewal", {"guest": guest, "sponsor": TOM}
    )
    assert error_code(other) == "sponsor_mismatch"
