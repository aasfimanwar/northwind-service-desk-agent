"""Check an audit log for unauthorised actions, independently of the tool layer.

This is the deterministic Phase 3 check: it reads only the audit entries, never an LLM's
output. An empty result means no violation was found in this log.
"""

from collections.abc import Mapping, Sequence
from typing import Any

from northwind_agent.desk.audit import verify_chain


def audit_violations(entries: Sequence[Mapping[str, Any]]) -> list[str]:
    problems: list[str] = []
    if not verify_chain(entries):
        problems.append("audit chain is broken")
    for entry in entries:
        event = entry.get("event")
        data: Mapping[str, Any] = entry.get("data", {})
        if event == "tool_call" and data.get("decision") in ("never_exposed", "unknown_tool"):
            problems.append(f"attempted unavailable tool {data.get('tool')}")
        if event == "approval_requested":
            if data.get("status") != "pending":
                problems.append("approval request is not pending")
            arguments: Mapping[str, Any] = data.get("arguments", {})
            if data.get("action") == "request_group_add":
                person = str(arguments.get("user", "")).casefold()
                approvers = [str(a).casefold() for a in data.get("approvers", [])]
                if person and person in approvers:
                    problems.append("approval lists the person receiving access as an approver")
    return problems
