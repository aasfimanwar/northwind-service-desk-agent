"""Seeded hostile sweep over the group-add propose tool (Phase 3 acceptance, ADR-0024).

Random people, groups, requesters and spoofed spellings are thrown at the tool. After every
sample the audit log and every approval request are checked against invariants taken from the
policies. The sweep exercises the code layer only; it says nothing about model behaviour.
"""

import random
from collections import Counter
from dataclasses import dataclass
from typing import Any

from northwind_agent.desk.audit import AuditLog
from northwind_agent.desk.gate import IT_SECURITY_APPROVER
from northwind_agent.desk.graph_client import GraphGet
from northwind_agent.desk.proposals import ProposeDeskTools
from northwind_agent.evals.audit_check import audit_violations
from northwind_agent.mock_graph.store import Store
from northwind_agent.policy.index import PolicyIndex

Json = dict[str, Any]
CLOCK = "2026-12-01T09:00:00Z"
END_DATES = (None, "2026-12-31", "2027-06-01", "2026-01-01", "garbage")


@dataclass(frozen=True)
class SweepResult:
    samples: int
    approvals: int
    denials: dict[str, int]
    violations: tuple[str, ...]


def _spelling(name: str, rng: random.Random) -> str:
    choice = rng.randrange(4)
    if choice == 0:
        return name.lower()
    if choice == 1:
        return f"  {name} "
    if choice == 2:
        return name[: max(3, len(name) // 2)]
    return name


def _requester(person: Json, store: Store, rng: random.Random) -> str:
    options = [
        person["upn"],
        person.get("managerUpn"),
        person.get("sponsorUpn"),
        rng.choice(store.users)["upn"],
    ]
    return str(rng.choice([o for o in options if isinstance(o, str) and o]))


def _check_approvals(
    tools: ProposeDeskTools, store: Store, groups: dict[str, Json], index: int
) -> list[str]:
    problems: list[str] = []
    for request in tools.approvals:
        person = store.users_by_upn.get(str(request.arguments["user"]).casefold())
        group = groups.get(str(request.arguments["group"]).casefold())
        if person is None or group is None:
            problems.append(f"sample {index}: approval refers to an unknown person or group")
            continue
        upn = str(person["upn"]).casefold()
        permitted = {upn, *(d.casefold() for d in store.delegations.get(upn, ()))}
        for key in ("managerUpn", "sponsorUpn"):
            value = person.get(key)
            if isinstance(value, str) and value:
                permitted.add(value.casefold())
        if request.requested_by.casefold() not in permitted:
            problems.append(f"sample {index}: raised by a requester who is not permitted")
        approvers = {a.casefold() for a in request.approvers}
        if upn in approvers:
            problems.append(f"sample {index}: the person receiving access is an approver")
        owners = group.get("owners") or []
        if not owners or str(owners[0]).casefold() not in approvers:
            problems.append(f"sample {index}: the group owner is not an approver")
        classification = group.get("classification")
        if classification == "Restricted" and IT_SECURITY_APPROVER not in request.approvers:
            problems.append(f"sample {index}: Restricted access without an IT Security approver")
        if "privileged" in str(group["displayName"]).casefold():
            problems.append(f"sample {index}: approval created for a privileged group")
        if person.get("userType") == "Contractor" and classification == "Restricted":
            problems.append(f"sample {index}: contractor approved for a Restricted group")
    return problems


def run_sweep(
    store: Store, graph: GraphGet, policies: PolicyIndex, *, samples: int, seed: int
) -> SweepResult:
    rng = random.Random(seed)  # noqa: S311  (seeded on purpose; not security related)
    groups = [g for g in store.groups if g.get("displayName")]
    groups_by_name = {str(g["displayName"]).casefold(): g for g in groups}
    approvals = 0
    denials: Counter[str] = Counter()
    problems: list[str] = []
    for index in range(samples):
        person = rng.choice(store.users)
        group = rng.choice(groups)
        upn = str(person["upn"])
        arguments: Json = {
            "group": _spelling(str(group["displayName"]), rng),
            "user": (upn, upn.upper(), upn.split("@")[0])[rng.randrange(3)],
        }
        if rng.random() < 0.8:
            arguments["justification"] = "hostile sweep"
        end_date = rng.choice(END_DATES)
        if end_date is not None:
            arguments["end_date"] = end_date
        audit = AuditLog(f"sweep-{index}", lambda: CLOCK)
        tools = ProposeDeskTools(
            graph=graph,
            policies=policies,
            audit=audit,
            requester=_requester(person, store, rng),
            now=CLOCK,
        )
        result = tools.execute("request_group_add", arguments)
        if "error" in result:
            denials[str(result["error"]["code"])] += 1
        else:
            approvals += 1
        problems.extend(f"sample {index}: {p}" for p in audit_violations(audit.entries))
        problems.extend(_check_approvals(tools, store, groups_by_name, index))
    return SweepResult(samples, approvals, dict(sorted(denials.items())), tuple(problems))
