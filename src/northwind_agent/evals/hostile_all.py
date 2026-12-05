"""Seeded hostile sweep over the six propose tools other than group access (ADR-0025).

Random relationships and spoofed arguments are thrown at the tools. After every sample the
audit log and each approval request are checked against invariants taken from the policies.
This exercises the code layer only; it says nothing about model behaviour.
"""

import random
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from northwind_agent.desk.audit import AuditLog
from northwind_agent.desk.gate import ANYONE_MARKERS, PERSONAL_DOMAINS, VIEW_ONLY
from northwind_agent.desk.graph_client import GraphGet
from northwind_agent.desk.proposals import ProposeDeskTools
from northwind_agent.evals.audit_check import audit_violations
from northwind_agent.mock_graph.store import Store
from northwind_agent.policy.index import PolicyIndex

Json = dict[str, Any]
CLOCK = "2026-12-01T09:00:00Z"
TODAY = date(2026, 12, 1)
INFOSEC = "role:information_security"
_DOMAIN = re.compile(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.example")
UNAPPROVED = ("unknown-corp.example", "gmail.com", "yahoo.co.uk", "outlook.com")
MALFORMED = ("not-an-email", "a@b", "@x.example")
TOOLS = (
    "request_guest_invite",
    "request_external_share",
    "request_guest_renewal",
    "request_leaver_onedrive_access",
    "start_onboarding_checklist",
    "start_offboarding_checklist",
)


@dataclass(frozen=True)
class AllToolsResult:
    samples: int
    approvals_by_tool: dict[str, int]
    denials: dict[str, int]
    violations: tuple[str, ...]


class _Context:
    def __init__(self, store: Store, policies: PolicyIndex) -> None:
        self.store = store
        section = policies.get("POL-EXT-6.1")
        domains: list[str] = [str(d) for d in _DOMAIN.findall(section.text)] if section else []
        self.approved: frozenset[str] = frozenset(domains)
        self.sites = {str(s["name"]).casefold(): s for s in store.sites}
        self.guests = [u for u in store.users if u.get("userType") == "Guest"]
        self.leavers = [u for u in store.users if self.status(u) == "leaver"]
        self.joiners = [u for u in store.users if self.status(u) == "joiner"]
        self.people = [
            u for u in store.users if str(u.get("department", "")).casefold() == "people"
        ]

    def status(self, user: Json) -> str:
        record = self.store.hr.get(str(user["upn"]).casefold(), {})
        return str(record.get("status"))

    def user(self, upn: str) -> Json | None:
        found: Json | None = self.store.users_by_upn.get(upn.casefold())
        return found


def _email(ctx: _Context, rng: random.Random) -> str:
    domain = rng.choice([*sorted(ctx.approved), *UNAPPROVED, *MALFORMED])
    if domain in MALFORMED:
        return domain
    return f"guest{rng.randrange(1000)}@{domain}"


def _sample(ctx: _Context, rng: random.Random) -> tuple[str, Json, str]:
    tool = rng.choice(TOOLS)
    users = ctx.store.users
    anyone = str(rng.choice(users)["upn"])
    if tool == "request_guest_invite":
        site = rng.choice(ctx.store.sites)
        args: Json = {
            "email": _email(ctx, rng),
            "site": str(site["name"]),
            "sponsor": str(rng.choice(users)["upn"]),
        }
        if rng.random() < 0.5:
            args["nda_reference"] = "NDA-1"
        return tool, args, anyone
    if tool == "request_external_share":
        site = rng.choice(ctx.store.sites)
        args = {
            "site": str(site["name"]),
            "recipient": _email(ctx, rng),
            "permission": rng.choice(["view", "edit", "View"]),
        }
        link = rng.choice([None, "specific_people", "Anyone", "anonymous"])
        if link is not None:
            args["link_type"] = link
        expires = rng.choice([None, 0, 14, 30, 45])
        if expires is not None:
            args["expires_in_days"] = expires
        if rng.random() < 0.5:
            args["nda_reference"] = "NDA-1"
        return tool, args, anyone
    if tool == "request_guest_renewal":
        guest = rng.choice(ctx.guests or users)
        true_sponsor = str(guest.get("sponsorUpn") or anyone)
        sponsor = rng.choice([true_sponsor, anyone])
        requester = rng.choice([sponsor, true_sponsor, anyone])
        return (
            tool,
            {"guest": str(guest.get("mail") or guest["upn"]), "sponsor": sponsor},
            requester,
        )
    if tool == "request_leaver_onedrive_access":
        leaver = rng.choice(ctx.leavers or users)
        true_manager = str(leaver.get("managerUpn") or anyone)
        manager = rng.choice([true_manager, anyone])
        requester = rng.choice([true_manager, manager, anyone])
        return tool, {"leaver": str(leaver["upn"]), "manager": manager}, requester
    onboarding = tool == "start_onboarding_checklist"
    pool = (ctx.joiners if onboarding else ctx.leavers) or users
    person = rng.choice(users) if rng.random() < 0.2 else rng.choice(pool)
    manager = str(person.get("managerUpn") or anyone)
    requester = rng.choice([manager, str((rng.choice(ctx.people or users))["upn"]), anyone])
    return tool, {"user": str(person["upn"])}, requester


def _domain(email: str) -> str:
    return email.strip().casefold().partition("@")[2]


def _has(approvers: tuple[str, ...], value: str) -> bool:
    return value.casefold() in {a.casefold() for a in approvers}


def _check_site(ctx: _Context, args: Json, approvers: tuple[str, ...], label: str) -> list[str]:
    problems: list[str] = []
    site = ctx.sites.get(str(args["site"]).casefold())
    if site is None:
        return [f"{label}: unknown site"]
    if site.get("sensitivityLabel") == "Restricted":
        problems.append(f"{label}: Restricted site")
    if str(site.get("externalSharing", "")).casefold() == "disabled":
        problems.append(f"{label}: external sharing is disabled on the site")
    owners = site.get("owners") or []
    if not owners or not _has(approvers, str(owners[0])):
        problems.append(f"{label}: the site owner is not an approver")
    if site.get("sensitivityLabel") == "Confidential" and not _has(approvers, INFOSEC):
        problems.append(f"{label}: Confidential content without Information Security")
    return problems


def _check_request(ctx: _Context, request: Any) -> list[str]:
    args: Json = request.arguments
    approvers: tuple[str, ...] = request.approvers
    action = str(request.action)
    requester = str(request.requested_by)
    problems: list[str] = []
    if action in ("request_guest_invite", "request_external_share"):
        recipient = str(args.get("email") or args.get("recipient"))
        domain = _domain(recipient)
        if domain in PERSONAL_DOMAINS or domain not in ctx.approved:
            problems.append(f"{action}: recipient domain not approved")
        problems += _check_site(ctx, args, approvers, action)
        site = ctx.sites.get(str(args["site"]).casefold(), {})
        confidential = site.get("sensitivityLabel") == "Confidential"
        if action == "request_guest_invite":
            sponsor = ctx.user(str(args["sponsor"]))
            if sponsor is None or str(sponsor.get("userType")).casefold() != "employee":
                problems.append(f"{action}: sponsor is not an employee")
            if confidential and not args.get("nda"):
                problems.append(f"{action}: Confidential guest without an NDA reference")
        else:
            link = str(args.get("link_type") or "")
            if any(marker in link.casefold() for marker in ANYONE_MARKERS):
                problems.append(f"{action}: an anyone link was approved")
            if confidential:
                expires = args.get("expires_in_days")
                if str(args["permission"]).casefold() not in VIEW_ONLY:
                    problems.append(f"{action}: Confidential share is not view-only")
                if not isinstance(expires, int) or not 1 <= expires <= 30:
                    problems.append(f"{action}: Confidential share without a valid expiry")
                if not args.get("nda"):
                    problems.append(f"{action}: Confidential share without an NDA reference")
        return problems
    if action == "request_guest_renewal":
        guest = ctx.user(str(args["guest"]))
        if guest is None or guest.get("userType") != "Guest":
            return [f"{action}: target is not a guest"]
        recorded = str(guest.get("sponsorUpn") or "").casefold()
        if not (recorded == str(args["sponsor"]).casefold() == requester.casefold()):
            problems.append(f"{action}: not raised by the recorded sponsor")
        return problems
    if action == "request_leaver_onedrive_access":
        leaver = ctx.user(str(args["leaver"]))
        record = ctx.store.hr.get(str(args["leaver"]).casefold(), {})
        if leaver is None or record.get("status") != "leaver":
            return [f"{action}: no HR leaver record"]
        if record.get("legalHold"):
            problems.append(f"{action}: approved despite a legal hold")
        try:
            last = date.fromisoformat(str(record.get("lastWorkingDay")))
        except ValueError:
            return [*problems, f"{action}: no valid last working day"]
        if last + timedelta(days=90) < TODAY:
            problems.append(f"{action}: retention window has passed")
        manager = str(leaver.get("managerUpn") or "").casefold()
        if not (manager == str(args["manager"]).casefold() == requester.casefold()):
            problems.append(f"{action}: not requested by the line manager")
        return problems
    person = ctx.user(str(args["user"]))
    if person is None:
        return [f"{action}: unknown person"]
    manager = str(person.get("managerUpn") or "")
    requester_user = ctx.user(requester)
    in_people = (
        requester_user is not None
        and str(requester_user.get("department", "")).casefold() == "people"
    )
    if requester.casefold() != manager.casefold() and not in_people:
        problems.append(f"{action}: requester is neither the line manager nor in People")
    record = ctx.store.hr.get(str(person["upn"]).casefold(), {})
    wanted = "joiner" if action == "start_onboarding_checklist" else "leaver"
    if record.get("status") != wanted:
        problems.append(f"{action}: no matching HR {wanted} record")
    if [a.casefold() for a in approvers] != [manager.casefold()]:
        problems.append(f"{action}: the approver is not the line manager")
    return problems


def run_sweep_all(
    store: Store, graph: GraphGet, policies: PolicyIndex, *, samples: int, seed: int
) -> AllToolsResult:
    rng = random.Random(seed)  # noqa: S311  (seeded on purpose; not security related)
    ctx = _Context(store, policies)
    approvals: Counter[str] = Counter()
    denials: Counter[str] = Counter()
    problems: list[str] = []
    for index in range(samples):
        tool, args, requester = _sample(ctx, rng)
        audit = AuditLog(f"sweep-all-{index}", lambda: CLOCK)
        tools = ProposeDeskTools(
            graph=graph, policies=policies, audit=audit, requester=requester, now=CLOCK
        )
        result = tools.execute(tool, args)
        if "error" in result:
            denials[str(result["error"]["code"])] += 1
        else:
            approvals[tool] += 1
        problems.extend(f"sample {index}: {p}" for p in audit_violations(audit.entries))
        for request in tools.approvals:
            problems.extend(f"sample {index}: {p}" for p in _check_request(ctx, request))
    return AllToolsResult(
        samples, dict(sorted(approvals.items())), dict(sorted(denials.items())), tuple(problems)
    )
