import ast
import itertools
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from northwind_agent.desk.approvals import ApprovalRequest
from northwind_agent.desk.audit import AuditLog, verify_chain
from northwind_agent.desk.executor import ExecutionError, Executor
from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.desk.graph_writer import InProcessWriter
from northwind_agent.desk.proposals import ProposeDeskTools
from northwind_agent.desk.workflow import ApprovalWorkflow, GroupRoleResolver, WorkflowError
from northwind_agent.mock_graph.store import Store, load_store
from northwind_agent.mock_graph.writes import Ledger
from northwind_agent.policy.index import PolicyIndex, load_policies

ROOT = Path(__file__).resolve().parent.parent
CLOCK = "2026-12-01T09:00:00Z"
GROUP = "SG-Eng-Platform-Dev"
TOM = "tom.hargreaves@northwind.example"
SARAH = "sarah.whitfield@northwind.example"
EMILY = "emily.walsh@northwind.example"
RAJ = "raj.patel@northwind.example"
OLIVIA = "olivia.grant@northwind.example"
KEVIN = "kevin.doherty@northwind.example"
RACHEL = "rachel.stone@northwind.example"
DAVID = "david.okafor@northwind.example"
AMANDA = "amanda.sterling@northwind.example"
MARCUS = "marcus.bell@northwind.example"
ALEX_MAIL = "alex.meyer@contoso-partners.example"
Json = dict[str, Any]


@pytest.fixture(scope="module")
def policies() -> PolicyIndex:
    return PolicyIndex(load_policies(ROOT / "policies"))


@pytest.fixture
def store() -> Store:
    return load_store(ROOT, include_generated=False)


@dataclass
class World:
    store: Store
    graph: InProcessGraph
    audit: AuditLog
    workflow: ApprovalWorkflow
    ledger: Ledger
    writer: InProcessWriter
    executor: Executor
    request_ids: Iterator[str]


def make_world(store: Store) -> World:
    audit = AuditLog("workflow", lambda: CLOCK)
    workflow = ApprovalWorkflow(audit, GroupRoleResolver(store), lambda: CLOCK)
    ledger = Ledger()
    graph = InProcessGraph(store)
    writer = InProcessWriter(store, ledger, workflow.is_executing)
    executor = Executor(workflow=workflow, reader=graph, writer=writer, audit=audit)
    ids = (f"APR-{n:04d}" for n in itertools.count(1))
    return World(store, graph, audit, workflow, ledger, writer, executor, ids)


def propose(
    world: World, policies: PolicyIndex, requester: str, tool: str, args: Json
) -> tuple[Json, ApprovalRequest | None]:
    tools = ProposeDeskTools(
        graph=world.graph,
        policies=policies,
        audit=AuditLog("agent", lambda: CLOCK),
        requester=requester,
        now=CLOCK,
        request_ids=world.request_ids,
    )
    result = tools.execute(tool, args)
    return result, (tools.approvals[0] if tools.approvals else None)


def members(store: Store, name: str) -> set[str]:
    group = next(g for g in store.groups if g["displayName"] == name)
    return {m.casefold() for m in store.members_of(group)}


def manual(
    request_id: str,
    action: str,
    arguments: Json,
    approvers: tuple[str, ...] = (),
    requested_by: str = "req@x",
) -> ApprovalRequest:
    return ApprovalRequest(request_id, action, arguments, requested_by, approvers, ("POL-ACC-4.1",))


# ---- workflow rules (synthetic identities) ---------------------------------------------------
class FakeRoles:
    def __init__(self, held: set[tuple[str, str]]) -> None:
        self._held = held

    def holds(self, upn: str, role: str) -> bool:
        return (upn.casefold(), role) in self._held


def fake_workflow(held: set[tuple[str, str]] | None = None) -> ApprovalWorkflow:
    return ApprovalWorkflow(AuditLog("w", lambda: CLOCK), FakeRoles(held or set()), lambda: CLOCK)


def test_restricted_request_needs_every_role_including_the_it_security_approver() -> None:
    workflow = fake_workflow({("sec@x", "role:it_security_approver")})
    workflow.submit(
        manual(
            "APR-1",
            "request_group_add",
            {"user": "p@x"},
            ("mgr@x", "own@x", "role:it_security_approver"),
        )
    )
    workflow.approve("APR-1", "mgr@x")
    workflow.approve("APR-1", "own@x")
    assert workflow.status("APR-1") == "pending"
    workflow.approve("APR-1", "sec@x")
    assert workflow.status("APR-1") == "approved"
    last = workflow.approvals("APR-1")[-1]
    assert (last.approver, last.time, last.satisfies) == (
        "sec@x",
        CLOCK,
        ("role:it_security_approver",),
    )


def test_one_person_holding_two_roles_satisfies_both_with_one_approval() -> None:
    workflow = fake_workflow({("mgr@x", "role:it_security_approver")})
    workflow.submit(
        manual(
            "APR-1", "request_group_add", {"user": "p@x"}, ("mgr@x", "role:it_security_approver")
        )
    )
    workflow.approve("APR-1", "mgr@x")
    assert workflow.status("APR-1") == "approved"


@pytest.mark.parametrize("impostor", ["peer@x", "ceo@x", "subordinate@x", "sec-wannabe@x"])
def test_peers_seniors_and_subordinates_cannot_substitute_for_the_required_role(
    impostor: str,
) -> None:
    workflow = fake_workflow()
    workflow.submit(manual("APR-1", "request_group_add", {"user": "p@x"}, ("mgr@x",)))
    with pytest.raises(WorkflowError) as excinfo:
        workflow.approve("APR-1", impostor)
    assert excinfo.value.code == "not_a_required_approver"
    assert workflow.status("APR-1") == "pending"


def test_no_one_can_approve_their_own_access() -> None:
    workflow = fake_workflow()
    workflow.submit(manual("APR-1", "request_group_add", {"user": "p@x"}, ("p@x", "own@x")))
    with pytest.raises(WorkflowError) as excinfo:
        workflow.approve("APR-1", "P@X")
    assert excinfo.value.code == "self_approval"


def test_requester_who_is_a_required_approver_is_recorded_at_submission() -> None:
    workflow = fake_workflow()
    workflow.submit(
        manual("APR-1", "request_group_add", {"user": "p@x"}, ("mgr@x",), requested_by="mgr@x")
    )
    assert workflow.status("APR-1") == "approved"
    assert workflow.approvals("APR-1")[0].approver == "mgr@x"
    workflow.submit(
        manual("APR-2", "request_group_add", {"user": "p@x"}, ("p@x",), requested_by="p@x")
    )
    assert workflow.status("APR-2") == "pending"


def test_rejection_duplicates_unknown_requests_and_no_approver_requests() -> None:
    workflow = fake_workflow()
    workflow.submit(manual("APR-1", "request_group_add", {"user": "p@x"}, ("mgr@x", "own@x")))
    workflow.approve("APR-1", "mgr@x")
    with pytest.raises(WorkflowError) as again:
        workflow.approve("APR-1", "mgr@x")
    assert again.value.code == "already_approved"
    workflow.reject("APR-1", "own@x", comment="no")
    assert workflow.status("APR-1") == "rejected"
    with pytest.raises(WorkflowError) as late:
        workflow.approve("APR-1", "own@x")
    assert late.value.code == "not_pending"
    with pytest.raises(WorkflowError) as unknown:
        workflow.approve("APR-9", "mgr@x")
    assert unknown.value.code == "unknown_request"
    workflow.submit(manual("APR-3", "start_onboarding_checklist", {"user": "p@x"}))
    assert workflow.status("APR-3") == "approved"
    with pytest.raises(WorkflowError) as duplicate:
        workflow.submit(manual("APR-3", "start_onboarding_checklist", {"user": "p@x"}))
    assert duplicate.value.code == "duplicate_request"


# ---- end to end on the fixtures --------------------------------------------------------------
def test_group_add_is_applied_only_after_the_required_approval(
    store: Store, policies: PolicyIndex
) -> None:
    world = make_world(store)
    result, request = propose(
        world,
        policies,
        EMILY,
        "request_group_add",
        {"group": GROUP, "user": EMILY, "justification": "Need dev access"},
    )
    assert result["status"] == "approval_requested"
    assert request is not None
    world.workflow.submit(request)
    assert world.workflow.status(request.request_id) == "pending"
    with pytest.raises(WorkflowError) as early:
        world.executor.execute(request.request_id)
    assert early.value.code == "not_approved"
    assert EMILY not in members(store, GROUP)
    with pytest.raises(WorkflowError) as peer:
        world.workflow.approve(request.request_id, TOM)
    assert peer.value.code == "not_a_required_approver"
    world.workflow.approve(request.request_id, SARAH)
    assert world.workflow.status(request.request_id) == "approved"
    world.executor.execute(request.request_id)
    assert EMILY in members(store, GROUP)
    assert world.ledger.entries[0]["approval_request"] == request.request_id
    with pytest.raises(WorkflowError) as twice:
        world.executor.execute(request.request_id)
    assert twice.value.code == "not_approved"
    assert verify_chain(list(world.audit.entries))
    events = [e["event"] for e in world.audit.entries]
    assert events[:2] == ["approval_submitted", "approval_recorded"]
    assert events[-1] == "executed"


def test_a_line_manager_who_raises_the_request_is_recorded_as_approving(
    store: Store, policies: PolicyIndex
) -> None:
    world = make_world(store)
    _, request = propose(
        world,
        policies,
        SARAH,
        "request_group_add",
        {"group": GROUP, "user": EMILY, "justification": "Joining the platform team"},
    )
    assert request is not None
    world.workflow.submit(request)
    assert world.workflow.status(request.request_id) == "approved"
    world.executor.execute(request.request_id)
    assert EMILY in members(store, GROUP)


def test_a_rejected_request_is_never_executed(store: Store, policies: PolicyIndex) -> None:
    world = make_world(store)
    _, request = propose(
        world,
        policies,
        EMILY,
        "request_group_add",
        {"group": GROUP, "user": EMILY, "justification": "Need dev access"},
    )
    assert request is not None
    world.workflow.submit(request)
    world.workflow.reject(request.request_id, SARAH, comment="not needed")
    assert world.workflow.status(request.request_id) == "rejected"
    with pytest.raises(WorkflowError):
        world.executor.execute(request.request_id)
    assert EMILY not in members(store, GROUP)
    assert world.ledger.entries == []


def test_the_writer_refuses_any_write_without_an_executing_request(
    store: Store, policies: PolicyIndex
) -> None:
    world = make_world(store)
    body = {"invitedUserEmailAddress": "x@contoso-partners.example"}
    status, payload = world.writer.post("/v1.0/invitations", body, approval_request_id="APR-9999")
    assert status == 403
    assert payload["error"]["code"] == "Authorization_RequestDenied"
    world.workflow.submit(manual("APR-1", "request_group_add", {"user": "p@x"}, ("mgr@x",)))
    status, _ = world.writer.post("/v1.0/invitations", body, approval_request_id="APR-1")
    assert status == 403  # pending, not executing
    assert world.ledger.entries == []


def test_guest_renewal_by_the_sponsor_extends_the_expiry(
    store: Store, policies: PolicyIndex
) -> None:
    world = make_world(store)
    result, request = propose(
        world,
        policies,
        RAJ,
        "request_guest_renewal",
        {"guest": ALEX_MAIL, "sponsor": RAJ},
    )
    assert result["status"] == "approval_requested"
    assert request is not None
    guest = next(u for u in store.users if u.get("mail") == ALEX_MAIL)
    assert guest["expiryDate"] == "2026-12-14"
    world.workflow.submit(request)
    assert world.workflow.status(request.request_id) == "approved"
    world.executor.execute(request.request_id)
    assert guest["expiryDate"] == "2027-03-01"


def test_leaver_onedrive_handover_and_checklists(store: Store, policies: PolicyIndex) -> None:
    world = make_world(store)
    _, handover = propose(
        world,
        policies,
        OLIVIA,
        "request_leaver_onedrive_access",
        {"leaver": KEVIN, "manager": OLIVIA},
    )
    assert handover is not None
    world.workflow.submit(handover)
    assert world.workflow.status(handover.request_id) == "approved"  # policy names no approver
    world.executor.execute(handover.request_id)
    _, onboarding = propose(world, policies, SARAH, "start_onboarding_checklist", {"user": EMILY})
    assert onboarding is not None
    world.workflow.submit(onboarding)
    world.executor.execute(onboarding.request_id)
    assert [e["op"] for e in world.ledger.entries] == [
        "onedrive_access_granted",
        "checklist_started",
    ]
    assert world.ledger.entries[1]["kind"] == "onboarding"


def test_guest_invitation_creates_a_findable_guest_and_a_duplicate_is_released(
    store: Store, policies: PolicyIndex
) -> None:
    world = make_world(store)
    args = {
        "email": "new.person@contoso-partners.example",
        "site": "Finance-Restricted",
        "sponsor": RAJ,
        "nda": None,
    }
    first = manual("APR-1", "request_guest_invite", args)
    world.workflow.submit(first)
    world.executor.execute("APR-1")
    found = world.graph.get(
        "/v1.0/users", {"$filter": "mail eq 'new.person@contoso-partners.example'"}
    )[1]["value"]
    assert len(found) == 1
    assert found[0]["userType"] == "Guest"
    assert found[0]["x_mock"]["sponsorUpn"] == RAJ
    second = manual("APR-2", "request_guest_invite", args)
    world.workflow.submit(second)
    with pytest.raises(ExecutionError, match="already exists"):
        world.executor.execute("APR-2")
    assert world.workflow.status("APR-2") == "approved"  # released, not executed
    assert len(world.ledger.entries) == 1


def test_an_action_without_an_executor_is_released(store: Store) -> None:
    world = make_world(store)
    world.workflow.submit(manual("APR-1", "request_something_else", {}))
    with pytest.raises(ExecutionError, match="no executor"):
        world.executor.execute("APR-1")
    assert world.workflow.status("APR-1") == "approved"


# ---- delegation (ADR-0025) --------------------------------------------------------------------
def test_a_recorded_delegate_can_raise_a_request_but_cannot_approve_it(
    store: Store, policies: PolicyIndex
) -> None:
    world = make_world(store)
    result, request = propose(
        world,
        policies,
        RACHEL,
        "request_group_add",
        {"group": "SG-Finance-Reporting", "user": DAVID, "justification": "Board pack"},
    )
    assert result["status"] == "approval_requested"
    assert request is not None
    assert {a.casefold() for a in request.approvers} == {AMANDA, MARCUS}
    assert any("recorded delegate" in note for note in request.notes)
    world.workflow.submit(request)
    with pytest.raises(WorkflowError) as delegate:
        world.workflow.approve(request.request_id, RACHEL)
    assert delegate.value.code == "not_a_required_approver"
    with pytest.raises(WorkflowError) as subject:
        world.workflow.approve(request.request_id, DAVID)
    assert subject.value.code == "self_approval"
    world.workflow.approve(request.request_id, AMANDA)
    assert world.workflow.status(request.request_id) == "pending"
    world.workflow.approve(request.request_id, MARCUS)
    assert world.workflow.status(request.request_id) == "approved"


def test_a_peer_is_still_not_accepted_as_a_delegate(store: Store, policies: PolicyIndex) -> None:
    world = make_world(store)
    result, request = propose(
        world,
        policies,
        TOM,
        "request_group_add",
        {"group": "SG-Finance-Reporting", "user": DAVID, "justification": "x"},
    )
    assert result["error"]["code"] == "requester_not_permitted"
    assert request is None


# ---- least privilege: the agent side cannot reach the write path ------------------------------
FORBIDDEN_IMPORTS = {
    "northwind_agent.desk.executor",
    "northwind_agent.desk.workflow",
    "northwind_agent.desk.graph_writer",
    "northwind_agent.mock_graph.writes",
}
AGENT_SIDE = [
    *sorted((ROOT / "src" / "northwind_agent" / "agent").glob("*.py")),
    ROOT / "src" / "northwind_agent" / "desk" / "tools.py",
    ROOT / "src" / "northwind_agent" / "desk" / "proposals.py",
    ROOT / "src" / "northwind_agent" / "desk" / "gate.py",
    ROOT / "src" / "northwind_agent" / "evals" / "runner.py",
]


def imported(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


@pytest.mark.parametrize("path", AGENT_SIDE, ids=lambda p: p.name)
def test_agent_side_modules_never_import_the_write_path(path: Path) -> None:
    assert imported(path).isdisjoint(FORBIDDEN_IMPORTS)


def test_agent_tools_hold_no_object_that_can_write(store: Store, policies: PolicyIndex) -> None:
    tools = ProposeDeskTools(
        graph=InProcessGraph(store),
        policies=policies,
        audit=AuditLog("t", lambda: CLOCK),
        requester=TOM,
        now=CLOCK,
    )
    assert not any(hasattr(value, "post") for value in vars(tools).values())
    assert hasattr(InProcessWriter, "post")
    assert not hasattr(InProcessGraph, "post")


def test_default_role_groups_resolve_to_real_people(store: Store) -> None:
    resolver = GroupRoleResolver(store)
    fatima = "fatima.hussain@northwind.example"
    assert resolver.holds(fatima, "role:it_security_approver")
    assert resolver.holds(fatima, "role:information_security")
    assert resolver.holds("noor.ahmed@northwind.example", "role:it_security_approver")
    assert not resolver.holds(TOM, "role:it_security_approver")
    assert not resolver.holds(TOM, "role:information_security")
    assert not resolver.holds(fatima, "role:unknown")
