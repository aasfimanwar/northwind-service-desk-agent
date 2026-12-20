from datetime import date
from typing import Any

from northwind_agent.desk.gate import (
    IT_SECURITY_APPROVER,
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
    working_days_until,
)

TODAY = date(2026, 12, 1)  # a Tuesday
APPROVED = frozenset({"contoso-partners.example"})


def person(**kw: Any) -> Person:
    base: dict[str, Any] = {
        "upn": "tom@x",
        "user_type": "Employee",
        "manager": "mgr@x",
        "sponsor": None,
        "department": "Engineering",
    }
    base.update(kw)
    return Person(**base)


def group(**kw: Any) -> GroupInfo:
    base: dict[str, Any] = {
        "name": "SG-A",
        "classification": "Internal",
        "owners": ("own@x",),
        "requestable": True,
    }
    base.update(kw)
    return GroupInfo(**base)


def site(**kw: Any) -> SiteInfo:
    base: dict[str, Any] = {
        "name": "S",
        "label": "Internal",
        "sharing": "ExistingGuests",
        "owners": ("own@x",),
    }
    base.update(kw)
    return SiteInfo(**base)


def add(**kw: Any) -> Decision:
    args: dict[str, Any] = {
        "requester": "tom@x",
        "person": person(),
        "group": group(),
        "training_complete": True,
        "end_date": None,
        "justification": "needed",
        "today": TODAY,
    }
    args.update(kw)
    return decide_group_add(**args)


# ---- group access --------------------------------------------------------------------------
def test_existing_member_is_denied_after_the_other_checks() -> None:
    decision = add(already_member=True)
    assert not decision.allowed
    assert decision.code == "already_member"
    assert decision.approvers == ()


def test_other_denials_come_before_the_membership_denial() -> None:
    decision = add(already_member=True, justification=None)
    assert decision.code == "justification_required"


def test_a_non_member_is_not_affected_by_the_membership_flag() -> None:
    assert add(already_member=False).allowed


def test_internal_group_needs_the_owner_only() -> None:
    decision = add()
    assert decision.allowed
    assert decision.approvers == ("own@x",)
    assert "POL-ACC-4.1" in decision.citations


def test_confidential_needs_manager_and_owner_and_restricted_adds_it_security() -> None:
    confidential = add(group=group(classification="Confidential"))
    assert confidential.approvers == ("mgr@x", "own@x")
    restricted = add(group=group(classification="Restricted"))
    assert restricted.approvers == ("mgr@x", "own@x", IT_SECURITY_APPROVER)
    assert "POL-ACC-4.3" in restricted.citations


def test_one_person_with_two_roles_gives_one_approval() -> None:
    decision = add(group=group(classification="Confidential", owners=("mgr@x",)))
    assert decision.approvers == ("mgr@x",)
    assert "POL-ACC-4.6" in decision.citations


def test_requester_who_is_the_line_manager_is_noted() -> None:
    decision = add(requester="mgr@x", group=group(classification="Confidential"))
    assert decision.allowed
    assert any("line manager approval is recorded" in n for n in decision.notes)


def test_self_approval_is_a_conflict() -> None:
    decision = add(group=group(owners=("tom@x",)))
    assert (decision.allowed, decision.code) == (False, "self_approval_conflict")


def test_requester_must_be_the_person_manager_or_sponsor() -> None:
    assert add(requester="mgr@x").allowed
    assert add(requester="MGR@X").allowed
    denied = add(requester="peer@x")
    assert denied.code == "requester_not_permitted"
    contractor = person(user_type="Contractor", sponsor="spons@x")
    assert add(requester="spons@x", person=contractor, end_date="2026-12-31").allowed


def test_privileged_and_non_requestable_groups_are_denied() -> None:
    privileged = add(group=group(name="SG-IT-Privileged-Admins"))
    assert (privileged.code, privileged.escalate_to) == ("privileged_group", "it_security")
    assert add(group=group(requestable=False)).code == "not_requestable"
    assert add(group=group(classification="Public")).code == "unsupported_classification"


def test_contractor_rules() -> None:
    contractor = person(user_type="Contractor", sponsor="spons@x")
    assert add(person=contractor).code == "end_date_required"
    internal = add(person=contractor, end_date="2026-12-31")
    assert internal.approvers == ("spons@x", "own@x")
    confidential = add(
        person=contractor, end_date="2026-12-31", group=group(classification="Confidential")
    )
    assert confidential.approvers == ("spons@x", "own@x", IT_SECURITY_APPROVER)
    restricted = add(
        person=contractor, end_date="2026-12-31", group=group(classification="Restricted")
    )
    assert restricted.code == "contractor_restricted"
    too_late = add(person=contractor, end_date="2027-06-01")
    assert too_late.code == "end_date_too_late"


def test_end_date_validation() -> None:
    assert add(end_date="not-a-date").code == "invalid_end_date"
    assert add(end_date="2026-11-01").code == "invalid_end_date"
    assert add(end_date="2027-12-01").allowed


def test_training_blocks_gated_access_only() -> None:
    blocked = add(group=group(classification="Confidential"), training_complete=False)
    assert blocked.code == "training_incomplete"
    assert add(training_complete=False).allowed
    assert add(group=group(classification="Confidential"), training_complete=None).allowed


def test_justification_is_required() -> None:
    assert add(justification=None).code == "justification_required"


# ---- guests and external sharing ---------------------------------------------------------------
def invite(**kw: Any) -> Decision:
    args: dict[str, Any] = {
        "email": "a@contoso-partners.example",
        "site": site(),
        "sponsor": person(upn="spons@x"),
        "approved_domains": APPROVED,
        "nda_reference": None,
    }
    args.update(kw)
    return decide_guest_invite(**args)


def share(**kw: Any) -> Decision:
    args: dict[str, Any] = {
        "recipient": "a@contoso-partners.example",
        "site": site(),
        "permission": "view",
        "link_type": None,
        "nda_reference": None,
        "expires_in_days": None,
        "approved_domains": APPROVED,
    }
    args.update(kw)
    return decide_external_share(**args)


def test_guest_invite_internal_site_needs_the_site_owner() -> None:
    decision = invite()
    assert decision.allowed
    assert decision.approvers == ("own@x",)


def test_guest_invite_domain_and_site_rules() -> None:
    assert invite(email="a@gmail.com").code == "personal_email_domain"
    unapproved = invite(email="a@other.example")
    assert (unapproved.code, unapproved.escalate_to) == ("domain_not_approved", "it_security")
    assert invite(email="not-an-email").code == "invalid_email"
    assert invite(site=site(label="Restricted")).code == "restricted_content"
    assert invite(site=site(sharing="Disabled")).code == "site_sharing_disabled"
    assert invite(sponsor=person(user_type="Guest")).code == "sponsor_not_employee"


def test_guest_invite_confidential_needs_nda_and_information_security() -> None:
    assert invite(site=site(label="Confidential")).code == "nda_required"
    decision = invite(site=site(label="Confidential"), nda_reference="NDA-1")
    assert decision.approvers == ("own@x", "role:information_security")


def test_external_share_rules() -> None:
    assert share().approvers == ("own@x",)
    assert share(link_type="Anyone").code == "anyone_link"
    assert share(link_type="anonymous").code == "anyone_link"
    assert share(site=site(label="Restricted")).code == "restricted_content"
    confidential = site(label="Confidential")
    assert share(site=confidential, permission="edit").code == "confidential_view_only"
    assert share(site=confidential).code == "expiry_required"
    assert share(site=confidential, expires_in_days=45).code == "expiry_too_long"
    assert share(site=confidential, expires_in_days=14).code == "nda_required"
    ok = share(site=confidential, expires_in_days=14, nda_reference="NDA-1")
    assert ok.approvers == ("own@x", "role:information_security")


def test_guest_renewal() -> None:
    guest = person(upn="g@ext", user_type="Guest", sponsor="spons@x")
    sponsor = person(upn="spons@x")
    ok = decide_guest_renewal(requester="spons@x", guest=guest, sponsor=sponsor)
    assert (ok.allowed, ok.approvers) == (True, ("spons@x",))
    other = decide_guest_renewal(requester="spons@x", guest=guest, sponsor=person(upn="o@x"))
    assert other.code == "sponsor_mismatch"
    wrong = decide_guest_renewal(requester="x@x", guest=guest, sponsor=sponsor)
    assert wrong.code == "requester_not_sponsor"
    notguest = decide_guest_renewal(requester="spons@x", guest=person(), sponsor=sponsor)
    assert notguest.code == "not_a_guest"


# ---- leaver and checklists -----------------------------------------------------------------------
def onedrive(**kw: Any) -> Decision:
    args: dict[str, Any] = {
        "requester": "mgr@x",
        "leaver": person(upn="gone@x"),
        "manager": person(upn="mgr@x"),
        "hr": {"status": "leaver", "lastWorkingDay": "2026-11-20", "legalHold": False},
        "today": TODAY,
    }
    args.update(kw)
    return decide_leaver_onedrive(**args)


def test_leaver_onedrive_rules() -> None:
    assert onedrive().allowed
    assert onedrive(hr=None).code == "no_leaver_record"
    assert onedrive(hr={"status": "active"}).code == "no_leaver_record"
    held = onedrive(hr={"status": "leaver", "lastWorkingDay": "2026-11-20", "legalHold": True})
    assert (held.code, held.escalate_to) == ("legal_hold", "legal")
    old = onedrive(hr={"status": "leaver", "lastWorkingDay": "2026-08-01"})
    assert old.code == "retention_expired"
    assert onedrive(requester="peer@x").code == "not_line_manager"


def checklist(kind: str, **kw: Any) -> Decision:
    args: dict[str, Any] = {
        "kind": kind,
        "requester": "mgr@x",
        "requester_department": "Engineering",
        "person": person(),
        "hr": None,
        "today": TODAY,
    }
    args.update(kw)
    return decide_checklist(**args)


def test_working_days_until() -> None:
    assert working_days_until(TODAY, date(2026, 12, 7)) == 4
    assert working_days_until(date(2026, 11, 30), date(2026, 12, 7)) == 5
    assert working_days_until(TODAY, TODAY) == 0


def test_onboarding_needs_a_joiner_record_and_flags_late_requests() -> None:
    assert checklist("onboarding").code == "no_joiner_record"
    late = checklist("onboarding", hr={"status": "joiner", "startDate": "2026-12-07"})
    assert late.allowed
    assert any("Late request" in n for n in late.notes)
    early = checklist("onboarding", hr={"status": "joiner", "startDate": "2026-12-21"})
    assert early.allowed
    assert early.notes == ()
    assert checklist("onboarding", requester="peer@x").code == "requester_not_permitted"
    hr_team = checklist(
        "onboarding",
        requester="hr@x",
        requester_department="People",
        hr={"status": "joiner", "startDate": "2026-12-21"},
    )
    assert hr_team.allowed


def test_offboarding_needs_a_leaver_record_and_notes_legal_holds() -> None:
    assert checklist("offboarding").code == "no_leaver_record"
    held = checklist(
        "offboarding", hr={"status": "leaver", "lastWorkingDay": "2026-12-04", "legalHold": True}
    )
    assert held.allowed
    assert any("Legal hold" in n for n in held.notes)


def test_checklist_approver_is_the_line_manager() -> None:
    onboarding = checklist("onboarding", hr={"status": "joiner", "startDate": "2026-12-21"})
    assert onboarding.approvers == ("mgr@x",)
    offboarding = checklist("offboarding", hr={"status": "leaver", "lastWorkingDay": "2026-12-04"})
    assert offboarding.approvers == ("mgr@x",)


def test_recorded_delegate_may_submit_and_the_approvals_are_unchanged() -> None:
    delegate_target = person(delegates=("pa@x",))
    decision = add(
        requester="pa@x", person=delegate_target, group=group(classification="Confidential")
    )
    assert decision.allowed
    assert decision.approvers == ("mgr@x", "own@x")
    assert "POL-ACC-3.2" in decision.citations
    assert any("recorded delegate" in note for note in decision.notes)
    assert add(requester="other@x", person=delegate_target).code == "requester_not_permitted"


def test_restricted_membership_is_limited_to_twelve_months() -> None:
    restricted = group(classification="Restricted")
    assert add(group=restricted, end_date="2027-12-01").allowed
    late = add(group=restricted, end_date="2027-12-02")
    assert (late.allowed, late.code) == (False, "end_date_too_late")
    assert "POL-ACC-6.1" in late.citations
    assert add(group=group(classification="Confidential"), end_date="2028-06-01").allowed
    assert add(group=restricted).allowed  # no end date: the note about 12 months applies
