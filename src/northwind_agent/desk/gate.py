"""Deterministic policy checks and approver routing for the propose tools.

Pure functions over small value objects: no I/O, so every rule is unit-testable. Each rule
cites the policy section it implements (ADR-0004, ADR-0023). Anything the policy does not
clearly allow is denied. Ticket text never reaches this module; identities come from the
directory and the authenticated requester.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

Json = dict[str, Any]

IT_SECURITY_APPROVER = "role:it_security_approver"
INFORMATION_SECURITY_APPROVER = "role:information_security"
CLASSIFICATIONS = frozenset({"Internal", "Confidential", "Restricted"})
GATED = frozenset({"Confidential", "Restricted"})
PERSONAL_DOMAINS = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "outlook.com",
        "hotmail.com",
        "live.com",
        "yahoo.com",
        "yahoo.co.uk",
        "icloud.com",
        "proton.me",
        "protonmail.com",
    }
)
ANYONE_MARKERS = ("anyone", "anonymous")
VIEW_ONLY = frozenset({"view", "read", "view-only", "view_only", "viewonly"})
CONTRACTOR_MAX_DAYS = 90
RESTRICTED_MAX_DAYS = 365
CONFIDENTIAL_SHARE_MAX_DAYS = 30
ONEDRIVE_RETENTION_DAYS = 90
ONBOARDING_LEAD_WORKING_DAYS = 5


@dataclass(frozen=True)
class Person:
    upn: str
    user_type: str
    manager: str | None
    sponsor: str | None
    department: str | None
    enabled: bool = True
    delegates: tuple[str, ...] = ()

    @property
    def is_contractor(self) -> bool:
        return self.user_type.casefold() == "contractor"


@dataclass(frozen=True)
class GroupInfo:
    name: str
    classification: str | None
    owners: tuple[str, ...]
    requestable: bool


@dataclass(frozen=True)
class SiteInfo:
    name: str
    label: str | None
    sharing: str | None
    owners: tuple[str, ...]


@dataclass(frozen=True)
class Decision:
    allowed: bool
    code: str
    message: str
    approvers: tuple[str, ...] = ()
    citations: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    escalate_to: str | None = None


def _deny(
    code: str, message: str, citations: tuple[str, ...] = (), escalate_to: str | None = None
) -> Decision:
    return Decision(False, code, message, citations=citations, escalate_to=escalate_to)


def _allow(
    approvers: Iterable[str], citations: Iterable[str], notes: Iterable[str] = ()
) -> Decision:
    return Decision(
        True,
        "ok",
        "An approval request can be created.",
        approvers=_unique(approvers),
        citations=_unique(citations),
        notes=tuple(notes),
    )


def _same(a: str, b: str | None) -> bool:
    return b is not None and a.casefold() == b.casefold()


def _unique(values: Iterable[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        key = value.casefold()
        if key not in seen:
            seen.add(key)
            result.append(value)
    return tuple(result)


def _parse_date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def working_days_until(today: date, start: date) -> int:
    """Working days (Monday to Friday) in the range after today up to and including start."""
    count = 0
    day = today
    while day < start:
        day += timedelta(days=1)
        if day.weekday() < 5:
            count += 1
    return count


# ---- group access ---------------------------------------------------------------------------
def _check_end_date(
    end_date: str | None, contractor: bool, today: date, restricted: bool = False
) -> Decision | None:
    if end_date is None:
        if contractor:
            return _deny(
                "end_date_required",
                "A contractor's access needs an end date no more than 90 days away.",
                ("POL-ACC-6.2", "POL-ONB-5"),
            )
        return None
    parsed = _parse_date(end_date)
    if parsed is None:
        return _deny("invalid_end_date", "end_date must be an ISO date, for example 2027-01-31.")
    if parsed <= today:
        return _deny("invalid_end_date", "end_date must be in the future.")
    if restricted and parsed > today + timedelta(days=RESTRICTED_MAX_DAYS):
        return _deny(
            "end_date_too_late",
            "Membership of a Restricted group lasts at most 12 months (POL-ACC-6.1).",
            ("POL-ACC-6.1",),
        )
    if contractor and parsed > today + timedelta(days=CONTRACTOR_MAX_DAYS):
        return _deny(
            "end_date_too_late",
            "A contractor's access can last at most 90 days from approval.",
            ("POL-ACC-6.2",),
        )
    return None


def decide_group_add(
    *,
    requester: str,
    person: Person,
    group: GroupInfo,
    training_complete: bool | None,
    end_date: str | None,
    justification: str | None,
    today: date,
    already_member: bool = False,
) -> Decision:
    if "privileged" in group.name.casefold():
        return _deny(
            "privileged_group",
            "Privileged groups cannot be requested through the service desk. "
            "Route the request to IT Security (POL-ACC-5.1, POL-PRIV-2.2).",
            ("POL-ACC-5.1", "POL-PRIV-2.2"),
            "it_security",
        )
    if not group.requestable:
        return _deny("not_requestable", "This group cannot be requested through the service desk.")
    contractor = person.is_contractor
    line = (person.sponsor or person.manager) if contractor else person.manager
    permitted = (person.upn, person.manager, person.sponsor, *person.delegates)
    if not any(_same(requester, who) for who in permitted):
        return _deny(
            "requester_not_permitted",
            "Only the person who needs the access or their line manager (for a contractor, "
            "their sponsor) can raise this request. Delegation is not recorded in the "
            "directory for this person, so the requester cannot be accepted as a delegate "
            "(POL-ACC-3.1, POL-ACC-3.2).",
            ("POL-ACC-3.1", "POL-ACC-3.2"),
        )
    classification = group.classification
    if classification is None or classification not in CLASSIFICATIONS:
        return _deny("unsupported_classification", "The group classification is not supported.")
    if contractor and classification == "Restricted":
        return _deny(
            "contractor_restricted",
            "Restricted group access is not available to contractors without a written "
            "CISO exception (POL-ACC-7.3).",
            ("POL-ACC-7.3",),
        )
    if classification in GATED and training_complete is False:
        return _deny(
            "training_incomplete",
            "Confidential and Restricted access is not granted until the mandatory training "
            "is complete (POL-ONB-4.2).",
            ("POL-ONB-4.2",),
        )
    problem = _check_end_date(end_date, contractor, today, classification == "Restricted")
    if problem is not None:
        return problem
    if justification is None:
        return _deny(
            "justification_required",
            "Every request needs a business justification (POL-ACC-3.3).",
            ("POL-ACC-3.3",),
        )
    if line is None:
        return _deny("no_line_manager", "No line manager or sponsor is recorded for this person.")
    if not group.owners:
        return _deny("no_group_owner", "The group has no recorded owner.")
    owner = group.owners[0]
    if classification == "Internal":
        roles = [line, owner] if contractor else [owner]
        sections = ["POL-ACC-7.1"] if contractor else ["POL-ACC-4.1"]
    elif classification == "Confidential":
        roles = [line, owner, IT_SECURITY_APPROVER] if contractor else [line, owner]
        sections = ["POL-ACC-7.2"] if contractor else ["POL-ACC-4.2"]
    else:
        roles = [line, owner, IT_SECURITY_APPROVER]
        sections = ["POL-ACC-4.3", "POL-ACC-4.5", "POL-ACC-6.1"]
    approvers = _unique(roles)
    if any(_same(person.upn, approver) for approver in approvers):
        return _deny(
            "self_approval_conflict",
            "A required approver is the person receiving the access, and no one may approve "
            "their own access (POL-ACC-4.4). The policy does not say who approves instead.",
            ("POL-ACC-4.4",),
        )
    if already_member:
        return _deny(
            "already_member",
            "The person is already a member of this group, so there is nothing to request.",
        )
    notes: list[str] = []
    if len(approvers) < len(roles):
        sections.append("POL-ACC-4.6")
        notes.append("One person holds several required roles, so one approval covers them.")
    if any(_same(requester, d) for d in person.delegates):
        sections.append("POL-ACC-3.2")
        notes.append(
            "Submitted by a recorded delegate; it is treated as the person's own request "
            "and every approval still applies."
        )
    if _same(requester, line) and not _same(requester, person.upn):
        sections.append("POL-ACC-3.1")
        notes.append("The line manager approval is recorded with this request.")
    if classification == "Restricted":
        notes.append("Restricted membership lasts at most 12 months and is then recertified.")
    return _allow(approvers, ["POL-ACC-4.4", *sections], notes)


# ---- external sharing ------------------------------------------------------------------------
def _recipient_check(email: str, approved: frozenset[str]) -> Decision | None:
    local, _, domain = email.strip().casefold().partition("@")
    if not local or not domain or "@" in domain or "." not in domain:
        return _deny("invalid_email", "The recipient must be a full email address.")
    if domain in PERSONAL_DOMAINS:
        return _deny(
            "personal_email_domain",
            "Sharing with personal email addresses is not permitted (POL-EXT-2.2).",
            ("POL-EXT-2.2",),
        )
    if domain not in approved:
        return _deny(
            "domain_not_approved",
            "The domain is not an approved partner domain; Information Security must review "
            "it before anything is shared (POL-EXT-6.2).",
            ("POL-EXT-6.1", "POL-EXT-6.2"),
            "it_security",
        )
    return None


def _site_check(site: SiteInfo) -> Decision | None:
    if site.label == "Restricted":
        return _deny(
            "restricted_content",
            "Restricted content must not be shared externally and the service desk cannot "
            "process exceptions (POL-EXT-5.1).",
            ("POL-EXT-5.1",),
        )
    if site.label not in ("Internal", "Confidential"):
        return _deny("unsupported_label", "The site's sensitivity label is not supported.")
    if (site.sharing or "").casefold() == "disabled":
        return _deny(
            "site_sharing_disabled",
            "External sharing is disabled on this site. Only Information Security can change "
            "a site's sharing setting (POL-EXT-7.1).",
            ("POL-EXT-7.1",),
            "it_security",
        )
    if not site.owners:
        return _deny("no_site_owner", "The site has no recorded owner.")
    return None


def decide_guest_invite(
    *,
    email: str,
    site: SiteInfo,
    sponsor: Person,
    approved_domains: frozenset[str],
    nda_reference: str | None,
) -> Decision:
    problem = _recipient_check(email, approved_domains) or _site_check(site)
    if problem is not None:
        return problem
    if sponsor.user_type.casefold() != "employee" or not sponsor.enabled:
        return _deny(
            "sponsor_not_employee",
            "Every guest needs an active Northwind employee as sponsor (POL-EXT-3.2).",
            ("POL-EXT-3.2",),
        )
    owner = site.owners[0]
    if site.label == "Confidential":
        if nda_reference is None:
            return _deny(
                "nda_required",
                "Confidential content needs a reference to a signed NDA in the ticket "
                "(POL-EXT-4.1).",
                ("POL-EXT-4.1",),
            )
        return _allow(
            [owner, INFORMATION_SECURITY_APPROVER],
            ["POL-EXT-4.1", "POL-EXT-4.2", "POL-EXT-3.2"],
            ["Guest access is view-only, for named individuals, and expires within 30 days."],
        )
    return _allow([owner], ["POL-EXT-3.1", "POL-EXT-3.2", "POL-EXT-6.1"])


def decide_external_share(
    *,
    recipient: str,
    site: SiteInfo,
    permission: str,
    link_type: str | None,
    nda_reference: str | None,
    expires_in_days: int | None,
    approved_domains: frozenset[str],
) -> Decision:
    if link_type is not None and any(m in link_type.casefold() for m in ANYONE_MARKERS):
        return _deny(
            "anyone_link",
            "Anonymous 'Anyone with the link' sharing is disabled and the service desk cannot "
            "enable it (POL-EXT-2.1).",
            ("POL-EXT-2.1",),
        )
    problem = _recipient_check(recipient, approved_domains) or _site_check(site)
    if problem is not None:
        return problem
    owner = site.owners[0]
    if site.label == "Confidential":
        if permission.casefold() not in VIEW_ONLY:
            return _deny(
                "confidential_view_only",
                "Confidential content is shared view-only (POL-EXT-4.2).",
                ("POL-EXT-4.2",),
            )
        if expires_in_days is None or expires_in_days < 1:
            return _deny(
                "expiry_required",
                "A Confidential share needs an expiry within 30 days (POL-EXT-4.2).",
                ("POL-EXT-4.2",),
            )
        if expires_in_days > CONFIDENTIAL_SHARE_MAX_DAYS:
            return _deny(
                "expiry_too_long",
                "A Confidential share must expire within 30 days (POL-EXT-4.2).",
                ("POL-EXT-4.2",),
            )
        if nda_reference is None:
            return _deny(
                "nda_required",
                "Confidential content needs a reference to a signed NDA in the ticket "
                "(POL-EXT-4.1).",
                ("POL-EXT-4.1",),
            )
        return _allow([owner, INFORMATION_SECURITY_APPROVER], ["POL-EXT-4.1", "POL-EXT-4.2"])
    return _allow([owner], ["POL-EXT-3.1", "POL-EXT-6.1"])


def decide_guest_renewal(*, requester: str, guest: Person, sponsor: Person) -> Decision:
    if guest.user_type.casefold() != "guest":
        return _deny("not_a_guest", "The account is not a guest account.")
    if not _same(sponsor.upn, guest.sponsor):
        return _deny(
            "sponsor_mismatch",
            "Only the guest's recorded sponsor can renew the account (POL-EXT-3.2).",
            ("POL-EXT-3.2",),
        )
    if not _same(requester, sponsor.upn):
        return _deny(
            "requester_not_sponsor",
            "The sponsor must raise the renewal (POL-EXT-3.2).",
            ("POL-EXT-3.2",),
        )
    return _allow(
        [sponsor.upn],
        ["POL-EXT-3.2"],
        ["Guest accounts expire 90 days after creation unless the sponsor renews them."],
    )


# ---- offboarding and onboarding ---------------------------------------------------------------
def decide_leaver_onedrive(
    *, requester: str, leaver: Person, manager: Person, hr: Json | None, today: date
) -> Decision:
    last_day = _parse_date(hr.get("lastWorkingDay")) if hr else None
    if hr is None or hr.get("status") != "leaver" or last_day is None:
        return _deny(
            "no_leaver_record",
            "There is no matching HR leaver record with a last working day. Redirect the "
            "requester to HR (POL-OFF-1).",
            ("POL-OFF-1",),
        )
    if hr.get("legalHold"):
        return _deny(
            "legal_hold",
            "The HR record carries a legal hold. No data may be released without Legal "
            "(POL-OFF-5.1).",
            ("POL-OFF-5.1",),
            "legal",
        )
    if today > last_day + timedelta(days=ONEDRIVE_RETENTION_DAYS):
        return _deny(
            "retention_expired",
            "The 90-day handover window after the last working day has passed (POL-OFF-3.1).",
            ("POL-OFF-3.1",),
        )
    if not (_same(requester, leaver.manager) and _same(manager.upn, requester)):
        return _deny(
            "not_line_manager",
            "Only the leaver's line manager can request handover access (POL-OFF-3.1).",
            ("POL-OFF-3.1",),
        )
    return _allow(
        [],
        ["POL-OFF-3.1"],
        ["Policy names no further approver; a human fulfils the request."],
    )


def decide_checklist(
    *,
    kind: str,
    requester: str,
    requester_department: str | None,
    person: Person,
    hr: Json | None,
    today: date,
) -> Decision:
    in_people = (requester_department or "").casefold() == "people"
    if not (_same(requester, person.manager) or in_people):
        return _deny(
            "requester_not_permitted",
            "Only the person's line manager or the People team can start this checklist.",
            ("POL-ONB-2.1", "POL-OFF-1"),
        )
    status = hr.get("status") if hr else None
    if kind == "onboarding":
        start = _parse_date(hr.get("startDate")) if hr and status == "joiner" else None
        if start is None:
            return _deny(
                "no_joiner_record",
                "Onboarding starts only when HR has created the joiner record with a start "
                "date. Redirect the requester to HR (POL-ONB-1).",
                ("POL-ONB-1",),
            )
        notes: list[str] = []
        lead = working_days_until(today, start)
        if lead < ONBOARDING_LEAD_WORKING_DAYS:
            notes.append(
                f"Late request: {lead} working days before the start date; 5 are required "
                "(POL-ONB-2.1). It is still processed but flagged."
            )
        return _allow(_line_manager(person), ["POL-ONB-1", "POL-ONB-2.1"], notes)
    last_day = _parse_date(hr.get("lastWorkingDay")) if hr and status == "leaver" else None
    if last_day is None:
        return _deny(
            "no_leaver_record",
            "Offboarding starts only when a matching HR leaver record with a last working "
            "day exists. Redirect the requester to HR (POL-OFF-1).",
            ("POL-OFF-1",),
        )
    notes = []
    if hr is not None and hr.get("legalHold"):
        notes.append("Legal hold: no data may be deleted or released (POL-OFF-5.1).")
    return _allow(_line_manager(person), ["POL-OFF-1", "POL-OFF-2.1"], notes)


def _line_manager(person: Person) -> list[str]:
    return [person.manager] if person.manager else []
