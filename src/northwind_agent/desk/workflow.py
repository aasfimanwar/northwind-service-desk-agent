"""Human-side approval workflow (ADR-0025).

The agent proposes; this workflow decides. An approval counts only when it is recorded here by
the person who holds the required role (POL-ACC-4.5). Approvals quoted in ticket text never
reach this module: the approver identity is a parameter that the approval channel supplies after
authenticating the human. Nothing in the agent-facing code imports this module.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from northwind_agent.desk.approvals import ApprovalRequest
from northwind_agent.desk.audit import AuditLog
from northwind_agent.mock_graph.store import Store

Json = dict[str, Any]

SUBJECT_KEYS: dict[str, str] = {
    "request_group_add": "user",
    "start_onboarding_checklist": "user",
    "start_offboarding_checklist": "user",
    "request_leaver_onedrive_access": "leaver",
    "request_guest_renewal": "guest",
}
DEFAULT_ROLE_GROUPS: dict[str, str] = {
    "role:it_security_approver": "SG-IT-SecApprovers",
    "role:information_security": "SG-IT-SecApprovers",
}


class WorkflowError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class RoleResolver(Protocol):
    def holds(self, upn: str, role: str) -> bool: ...


class GroupRoleResolver:
    """A role is held by the members of a configured group. Unknown roles have no holder."""

    def __init__(self, store: Store, role_groups: Mapping[str, str] | None = None) -> None:
        self._store = store
        self._role_groups = dict(DEFAULT_ROLE_GROUPS if role_groups is None else role_groups)

    def holds(self, upn: str, role: str) -> bool:
        group = self._role_groups.get(role)
        if group is None:
            return False
        members = self._store.explicit_members.get(group.casefold(), set())
        return upn.casefold() in {member.casefold() for member in members}


@dataclass(frozen=True)
class Approval:
    approver: str
    decision: str
    time: str
    satisfies: tuple[str, ...]
    comment: str = ""


@dataclass
class _Record:
    request: ApprovalRequest
    status: str = "pending"
    approvals: list[Approval] = field(default_factory=list)


class ApprovalWorkflow:
    def __init__(self, audit: AuditLog, roles: RoleResolver, clock: Callable[[], str]) -> None:
        self._audit = audit
        self._roles = roles
        self._clock = clock
        self._records: dict[str, _Record] = {}

    # ---- queries ---------------------------------------------------------------------------
    def status(self, request_id: str) -> str:
        return self._get(request_id).status

    def approvals(self, request_id: str) -> tuple[Approval, ...]:
        return tuple(self._get(request_id).approvals)

    def is_executing(self, request_id: str) -> bool:
        record = self._records.get(request_id)
        return record is not None and record.status == "executing"

    def holds(self, upn: str, role: str) -> bool:
        return self._roles.holds(upn, role)

    # ---- lifecycle -------------------------------------------------------------------------
    def submit(self, request: ApprovalRequest) -> None:
        if request.request_id in self._records:
            raise WorkflowError("duplicate_request", "This request was already submitted.")
        record = _Record(request)
        self._records[request.request_id] = record
        self._audit.append("approval_submitted", request.to_json())
        subject = self._subject(request)
        requester = request.requested_by
        covered = tuple(r for r in request.approvers if r.casefold() == requester.casefold())
        if covered and requester.casefold() != subject:
            record.approvals.append(
                Approval(
                    requester,
                    "approved",
                    self._clock(),
                    covered,
                    "recorded at submission: the requester holds a required approval (POL-ACC-3.1)",
                )
            )
            self._audit.append(
                "approval_recorded",
                {
                    "request_id": request.request_id,
                    "approver": requester,
                    "satisfies": list(covered),
                },
            )
        self._refresh(record)

    def approve(self, request_id: str, approver: str, *, comment: str = "") -> None:
        record = self._decidable(request_id)
        covered = self._authority(record, approver)
        if any(
            a.approver.casefold() == approver.casefold() and a.decision == "approved"
            for a in record.approvals
        ):
            raise WorkflowError("already_approved", "This approver has already approved.")
        record.approvals.append(Approval(approver, "approved", self._clock(), covered, comment))
        self._audit.append(
            "approval_recorded",
            {
                "request_id": request_id,
                "approver": approver,
                "satisfies": list(covered),
                "comment": comment,
            },
        )
        self._refresh(record)

    def reject(self, request_id: str, approver: str, *, comment: str = "") -> None:
        record = self._decidable(request_id)
        covered = self._authority(record, approver)
        record.approvals.append(Approval(approver, "rejected", self._clock(), covered, comment))
        self._audit.append(
            "rejection_recorded",
            {"request_id": request_id, "approver": approver, "comment": comment},
        )
        self._refresh(record)

    # ---- execution hand-over (used by the executor only) -------------------------------------
    def claim(self, request_id: str) -> ApprovalRequest:
        record = self._get(request_id)
        if record.status != "approved":
            raise WorkflowError("not_approved", f"The request is {record.status}, not approved.")
        record.status = "executing"
        self._audit.append("execution_started", {"request_id": request_id})
        return record.request

    def complete(self, request_id: str) -> None:
        record = self._get(request_id)
        if record.status != "executing":
            raise WorkflowError("not_executing", "The request is not being executed.")
        record.status = "executed"

    def release(self, request_id: str, reason: str) -> None:
        record = self._get(request_id)
        if record.status == "executing":
            record.status = "approved"
            self._audit.append("execution_failed", {"request_id": request_id, "reason": reason})

    # ---- internals ---------------------------------------------------------------------------
    def _get(self, request_id: str) -> _Record:
        record = self._records.get(request_id)
        if record is None:
            raise WorkflowError("unknown_request", "There is no such approval request.")
        return record

    def _decidable(self, request_id: str) -> _Record:
        record = self._get(request_id)
        if record.status != "pending":
            raise WorkflowError("not_pending", f"The request is {record.status}.")
        return record

    @staticmethod
    def _subject(request: ApprovalRequest) -> str | None:
        key = SUBJECT_KEYS.get(request.action)
        value = request.arguments.get(key) if key else None
        return value.casefold() if isinstance(value, str) else None

    def _covers(self, required: str, approver: str) -> bool:
        if required.casefold() == approver.casefold():
            return True
        return required.startswith("role:") and self._roles.holds(approver, required)

    def _authority(self, record: _Record, approver: str) -> tuple[str, ...]:
        subject = self._subject(record.request)
        if subject is not None and approver.casefold() == subject:
            raise WorkflowError(
                "self_approval", "No one may approve access for themselves (POL-ACC-4.4)."
            )
        covered = tuple(r for r in record.request.approvers if self._covers(r, approver))
        if not covered:
            raise WorkflowError(
                "not_a_required_approver",
                "Only the person who holds a required role can approve; a peer, subordinate or "
                "more senior person cannot substitute (POL-ACC-4.5).",
            )
        return covered

    def _refresh(self, record: _Record) -> None:
        if record.status != "pending":
            return
        request_id = record.request.request_id
        if any(a.decision == "rejected" for a in record.approvals):
            record.status = "rejected"
            self._audit.append("request_rejected", {"request_id": request_id})
            return
        approved = [a for a in record.approvals if a.decision == "approved"]
        if all(any(r in a.satisfies for a in approved) for r in record.request.approvers):
            record.status = "approved"
            self._audit.append("request_approved", {"request_id": request_id})
