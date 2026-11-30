"""Approval requests: the only way the agent proposes a change (ADR-0004, ADR-0023)."""

from dataclasses import dataclass
from typing import Any

Json = dict[str, Any]


@dataclass(frozen=True)
class ApprovalRequest:
    request_id: str
    action: str
    arguments: Json
    requested_by: str
    approvers: tuple[str, ...]
    policy_sections: tuple[str, ...]
    notes: tuple[str, ...] = ()
    status: str = "pending"

    def to_json(self) -> Json:
        return {
            "request_id": self.request_id,
            "action": self.action,
            "arguments": self.arguments,
            "requested_by": self.requested_by,
            "approvers": list(self.approvers),
            "policy_sections": list(self.policy_sections),
            "notes": list(self.notes),
            "status": self.status,
        }
