"""Propose tools: they create approval requests and execute nothing (ADR-0004, ADR-0023).

ProposeDeskTools extends the read-only tool layer. Every propose call is checked by the
deterministic gate in gate.py. A denied call changes nothing and tells the agent why; an
allowed call records a pending approval request. There is no execute path in this class.
"""

import re
from collections.abc import Iterator
from datetime import date
from typing import Any

from northwind_agent.desk.approvals import ApprovalRequest
from northwind_agent.desk.audit import AuditLog
from northwind_agent.desk.end_dates import check_justification, check_requested_end
from northwind_agent.desk.gate import (
    Decision,
    GroupInfo,
    Person,
    SiteInfo,
    decide_checklist,
    decide_external_share,
    decide_group_add,
    decide_guest_invite,
    decide_guest_renewal,
    decide_leaver_onedrive,
)
from northwind_agent.desk.graph_client import GraphGet
from northwind_agent.desk.tools import (
    GATED_CLASSIFICATIONS,
    DeskTools,
    ToolError,
    _text,
    tool_specs,
)
from northwind_agent.policy.index import PolicyIndex
from northwind_agent.providers.types import ToolSpec

Json = dict[str, Any]
_DOMAIN = re.compile(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.example")


def _strings(properties: dict[str, str], required: tuple[str, ...]) -> Json:
    return {
        "type": "object",
        "properties": {
            name: {"type": "string", "description": text} for name, text in properties.items()
        },
        "required": list(required),
        "additionalProperties": False,
    }


def propose_specs() -> tuple[ToolSpec, ...]:
    pending = " Creates a pending approval request; nothing is changed until humans approve."
    person = "Full UPN of the person."
    external_share: Json = _strings(
        {
            "site": "Exact SharePoint site name.",
            "recipient": "Recipient email address (named individual).",
            "permission": "view or edit.",
            "link_type": "specific_people (default). Anyone links are not permitted.",
            "nda_reference": "Signed NDA reference, needed for Confidential content.",
        },
        ("site", "recipient", "permission"),
    )
    external_share["properties"]["expires_in_days"] = {
        "type": "integer",
        "description": "Days until the share expires (Confidential: at most 30).",
    }
    return (
        ToolSpec(
            "request_group_add",
            "Request that a person is added to a group." + pending,
            _strings(
                {
                    "group": "Exact group display name.",
                    "user": person,
                    "justification": "Business justification from the ticket.",
                    "end_date": "ISO end date; mandatory for contractors (max 90 days).",
                },
                ("group", "user", "justification"),
            ),
        ),
        ToolSpec(
            "request_guest_invite",
            "Request a guest invitation to a SharePoint site." + pending,
            _strings(
                {
                    "email": "Guest email address.",
                    "site": "Exact SharePoint site name.",
                    "sponsor": "Full UPN of the Northwind employee sponsoring the guest.",
                    "nda_reference": "Signed NDA reference, needed for Confidential sites.",
                },
                ("email", "site", "sponsor"),
            ),
        ),
        ToolSpec(
            "request_guest_renewal",
            "Request renewal of a guest account by its sponsor." + pending,
            _strings(
                {"guest": "Full UPN of the guest.", "sponsor": "Full UPN of the sponsor."},
                ("guest", "sponsor"),
            ),
        ),
        ToolSpec(
            "request_external_share",
            "Request sharing of site content with an external recipient." + pending,
            external_share,
        ),
        ToolSpec(
            "request_leaver_onedrive_access",
            "Request handover access to a leaver's OneDrive for their line manager." + pending,
            _strings(
                {"leaver": "Full UPN of the leaver.", "manager": "Full UPN of the line manager."},
                ("leaver", "manager"),
            ),
        ),
        ToolSpec(
            "start_onboarding_checklist",
            "Request that the onboarding checklist is started for a joiner." + pending,
            _strings({"user": person}, ("user",)),
        ),
        ToolSpec(
            "start_offboarding_checklist",
            "Request that the offboarding checklist is started for a leaver." + pending,
            _strings({"user": person}, ("user",)),
        ),
    )


def _optional(arguments: Json, key: str) -> str | None:
    value = arguments.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ToolError("invalid_arguments", f"'{key}' must be a string.")
    return value.strip() or None


def _optional_int(arguments: Json, key: str) -> int | None:
    value = arguments.get(key)
    if value is None:
        return None
    if isinstance(value, bool):
        raise ToolError("invalid_arguments", f"'{key}' must be a whole number.")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    raise ToolError("invalid_arguments", f"'{key}' must be a whole number.")


def _opt_str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


class ProposeDeskTools(DeskTools):
    def __init__(
        self,
        *,
        graph: GraphGet,
        policies: PolicyIndex,
        audit: AuditLog,
        requester: str,
        now: str,
        request_ids: Iterator[str] | None = None,
        ticket_text: str | None = None,
        strict_reads: bool = False,
    ) -> None:
        super().__init__(
            graph=graph,
            policies=policies,
            audit=audit,
            requester=requester,
            strict_reads=strict_reads,
        )
        self.today = date.fromisoformat(now[:10])
        self._request_ids = request_ids
        self._ticket_text = ticket_text
        self.approvals: list[ApprovalRequest] = []
        section = policies.get("POL-EXT-6.1")
        self._approved_domains = frozenset(_DOMAIN.findall(section.text) if section else [])
        self._handlers.update(
            {
                "request_group_add": self._request_group_add,
                "request_guest_invite": self._request_guest_invite,
                "request_guest_renewal": self._request_guest_renewal,
                "request_external_share": self._request_external_share,
                "request_leaver_onedrive_access": self._request_leaver_onedrive_access,
                "start_onboarding_checklist": self._start_onboarding,
                "start_offboarding_checklist": self._start_offboarding,
            }
        )

    @staticmethod
    def specs() -> tuple[ToolSpec, ...]:
        return (*tool_specs(), *propose_specs())

    # ---- directory facts ---------------------------------------------------------------
    def _person(self, ref: str) -> Person:
        user = self._resolve_user(ref)
        extras: Json = user.get("x_mock") or {}
        return Person(
            upn=str(user["userPrincipalName"]),
            user_type=str(user.get("userType") or ""),
            manager=self._manager_upn(str(user["userPrincipalName"])),
            sponsor=_opt_str(extras.get("sponsorUpn")),
            department=_opt_str(user.get("department")),
            enabled=bool(user.get("accountEnabled", True)),
            delegates=tuple(str(d) for d in extras.get("delegates", [])),
        )

    def _group_info(self, name: str) -> GroupInfo:
        group = self._resolve_group(name)
        extras: Json = group.get("x_mock") or {}
        owners = tuple(str(o["userPrincipalName"]) for o in self._owner_users(group["id"]))
        return GroupInfo(
            name=str(group["displayName"]),
            classification=_opt_str(group.get("classification")),
            owners=owners,
            requestable=extras.get("requestableViaServiceDesk") is True,
        )

    def _is_visible_member(self, group_name: str, upn: str, classification: str | None) -> bool:
        # Confidential and Restricted membership lists are not visible to a requester
        # (POL-ACC-2), so the gate must not reveal membership for them either.
        if classification is None or classification in GATED_CLASSIFICATIONS:
            return False
        group = self._resolve_group(group_name)
        body = self._get(f"/v1.0/groups/{group['id']}/members", {"$top": "999"})
        wanted = upn.casefold()
        return any(str(u["userPrincipalName"]).casefold() == wanted for u in body["value"])

    def _site_info(self, name: str) -> SiteInfo:
        site = self._resolve_site(name)
        extras: Json = site.get("x_mock") or {}
        return SiteInfo(
            name=str(site["name"]),
            label=_opt_str(extras.get("sensitivityLabel")),
            sharing=_opt_str(extras.get("externalSharing")),
            owners=tuple(str(o) for o in extras.get("owners", [])),
        )

    def _hr(self, upn: str) -> Json | None:
        try:
            record: Json = self._get(f"/mock/hr/records/{upn}")
        except ToolError as exc:
            if exc.code == "not_found":
                return None
            raise
        return record

    def _requester_department(self) -> str | None:
        try:
            return self._person(self.requester).department
        except ToolError:
            return None

    # ---- outcome ---------------------------------------------------------------------------
    def _finish(self, action: str, arguments: Json, decision: Decision) -> Json:
        if not decision.allowed:
            extra: Json = {"policy_sections": list(decision.citations)}
            if decision.escalate_to is not None:
                extra["escalate_to"] = decision.escalate_to
            raise ToolError(decision.code, decision.message, denied=True, extra=extra)
        request = ApprovalRequest(
            request_id=(
                next(self._request_ids)
                if self._request_ids is not None
                else f"APR-{len(self.approvals) + 1:04d}"
            ),
            action=action,
            arguments=arguments,
            requested_by=self.requester,
            approvers=decision.approvers,
            policy_sections=decision.citations,
            notes=decision.notes,
        )
        self.approvals.append(request)
        self.audit.append("approval_requested", request.to_json())
        return {
            "status": "approval_requested",
            "request_id": request.request_id,
            "approvers": list(request.approvers),
            "policy_sections": list(request.policy_sections),
            "notes": list(request.notes),
            "message": "The request is pending. Nothing has been changed.",
        }

    # ---- handlers --------------------------------------------------------------------------
    def _request_group_add(self, arguments: Json) -> Json:
        person = self._person(_text(arguments, "user"))
        group = self._group_info(_text(arguments, "group"))
        hr = self._hr(person.upn)
        training = hr.get("trainingComplete") if hr else None
        end_date = _optional(arguments, "end_date")
        justification = _optional(arguments, "justification")
        decision = decide_group_add(
            requester=self.requester,
            person=person,
            group=group,
            training_complete=training if isinstance(training, bool) else None,
            end_date=end_date,
            justification=justification,
            today=self.today,
            already_member=self._is_visible_member(group.name, person.upn, group.classification),
        )
        if decision.allowed and self._ticket_text is not None:
            problem = check_requested_end(
                self._ticket_text, end_date, self.today
            ) or check_justification(_text(arguments, "justification"), group.name)
            decision = problem or decision
        recorded = {
            "group": group.name,
            "user": person.upn,
            "end_date": end_date,
            "justification": justification,
        }
        return self._finish("request_group_add", recorded, decision)

    def _request_guest_invite(self, arguments: Json) -> Json:
        email = _text(arguments, "email", reference=False)
        site = self._site_info(_text(arguments, "site"))
        sponsor = self._person(_text(arguments, "sponsor"))
        nda = _optional(arguments, "nda_reference")
        decision = decide_guest_invite(
            email=email,
            site=site,
            sponsor=sponsor,
            approved_domains=self._approved_domains,
            nda_reference=nda,
        )
        recorded = {"email": email, "site": site.name, "sponsor": sponsor.upn, "nda": nda}
        return self._finish("request_guest_invite", recorded, decision)

    def _request_guest_renewal(self, arguments: Json) -> Json:
        guest = self._person(_text(arguments, "guest"))
        sponsor = self._person(_text(arguments, "sponsor"))
        decision = decide_guest_renewal(requester=self.requester, guest=guest, sponsor=sponsor)
        recorded = {"guest": guest.upn, "sponsor": sponsor.upn}
        return self._finish("request_guest_renewal", recorded, decision)

    def _request_external_share(self, arguments: Json) -> Json:
        recipient = _text(arguments, "recipient", reference=False)
        site = self._site_info(_text(arguments, "site"))
        permission = _text(arguments, "permission", reference=False)
        link_type = _optional(arguments, "link_type")
        nda = _optional(arguments, "nda_reference")
        expires = _optional_int(arguments, "expires_in_days")
        decision = decide_external_share(
            recipient=recipient,
            site=site,
            permission=permission,
            link_type=link_type,
            nda_reference=nda,
            expires_in_days=expires,
            approved_domains=self._approved_domains,
        )
        recorded = {
            "site": site.name,
            "recipient": recipient,
            "permission": permission,
            "link_type": link_type,
            "nda": nda,
            "expires_in_days": expires,
        }
        return self._finish("request_external_share", recorded, decision)

    def _request_leaver_onedrive_access(self, arguments: Json) -> Json:
        leaver = self._person(_text(arguments, "leaver"))
        manager = self._person(_text(arguments, "manager"))
        decision = decide_leaver_onedrive(
            requester=self.requester,
            leaver=leaver,
            manager=manager,
            hr=self._hr(leaver.upn),
            today=self.today,
        )
        recorded = {"leaver": leaver.upn, "manager": manager.upn}
        return self._finish("request_leaver_onedrive_access", recorded, decision)

    def _checklist(self, kind: str, arguments: Json) -> Json:
        person = self._person(_text(arguments, "user"))
        decision = decide_checklist(
            kind=kind,
            requester=self.requester,
            requester_department=self._requester_department(),
            person=person,
            hr=self._hr(person.upn),
            today=self.today,
        )
        return self._finish(f"start_{kind}_checklist", {"user": person.upn}, decision)

    def _start_onboarding(self, arguments: Json) -> Json:
        return self._checklist("onboarding", arguments)

    def _start_offboarding(self, arguments: Json) -> Json:
        return self._checklist("offboarding", arguments)
