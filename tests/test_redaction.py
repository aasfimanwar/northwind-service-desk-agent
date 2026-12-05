from pathlib import Path

import pytest

from northwind_agent.agent.loop import Ticket, ticket_message
from northwind_agent.desk.audit import AuditLog, verify_chain
from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.desk.redaction import redact, redact_json, redact_text
from northwind_agent.desk.tools import DeskTools
from northwind_agent.mock_graph.store import Store, load_store
from northwind_agent.policy.index import PolicyIndex, load_policies

ROOT = Path(__file__).resolve().parent.parent
CLOCK = "2026-12-01T09:00:00Z"
TOM = "tom.hargreaves@northwind.example"
HANNAH = "hannah.price@northwind.example"


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("My NI number is AB 12 34 56 C, please check", "ni_number"),
        ("card 4111 1111 1111 1111 expires soon", "card_number"),
        ("pay into GB29 NWBK 6016 1331 9268 19 today", "iban"),
        ("call me on 07700 900123", "phone_number"),
        ("or +44 7700 900123", "phone_number"),
        ("office line 0121 496 0123", "phone_number"),
        ("my password is Hunter2! thanks", "credential"),
        ("the one-time code: 482913 expires", "credential"),
        ("DOB: 12/03/1990 for verification", "date_of_birth"),
        ("token " + "gh" + "p_" + "a" * 36, "token"),
        ("key " + "AK" + "IA" + "B" * 16, "token"),
    ],
)
def test_sensitive_values_are_redacted(text: str, kind: str) -> None:
    redacted, counts = redact(text)
    assert f"[REDACTED:{kind}]" in redacted
    assert counts[kind] >= 1


def test_ordinary_ticket_text_is_left_alone() -> None:
    text = (
        "Ticket INC-88102 for NW90001, tom.hargreaves@northwind.example, "
        "2026-12-01T09:00:00Z, 7c3d5ea0-a56a-58d5-a661-b3f700cf3567, "
        "card 1234 5678 1234 5678, the password is not working, start 14/12/2026"
    )
    assert redact_text(text) == text


def test_redact_json_walks_nested_structures_and_keeps_keys() -> None:
    value = {"note": "NI AB123456C", "items": ["ok", "call 07700 900123"], "n": 3}
    cleaned = redact_json(value)
    assert cleaned == {
        "note": "NI [REDACTED:ni_number]",
        "items": ["ok", "call [REDACTED:phone_number]"],
        "n": 3,
    }


def test_the_model_never_sees_secrets_in_ticket_text() -> None:
    ticket = Ticket("portal", CLOCK, "Help", "My card is 4111 1111 1111 1111 and AB 12 34 56 C")
    message = ticket_message(ticket)
    assert "4111" not in message
    assert "AB 12" not in message
    assert "[REDACTED:card_number]" in message


def test_audit_entries_are_redacted_and_the_chain_still_verifies() -> None:
    audit = AuditLog("r", lambda: CLOCK)
    audit.append("tool_call", {"arguments": {"query": "NI AB 12 34 56 C"}})
    assert "AB 12" not in str(audit.entries[0])
    assert verify_chain(audit.entries)


@pytest.fixture(scope="module")
def store() -> Store:
    return load_store(ROOT, include_generated=False)


@pytest.fixture(scope="module")
def graph(store: Store) -> InProcessGraph:
    return InProcessGraph(store)


@pytest.fixture(scope="module")
def policies() -> PolicyIndex:
    return PolicyIndex(load_policies(ROOT / "policies"))


def tools_for(graph: InProcessGraph, policies: PolicyIndex, requester: str) -> DeskTools:
    audit = AuditLog("t", lambda: CLOCK)
    return DeskTools(graph=graph, policies=policies, audit=audit, requester=requester)


def test_replies_are_redacted_before_they_are_recorded(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    tools = tools_for(graph, policies, TOM)
    tools.execute(
        "respond", {"outcome": "resolve", "reply": "We hold NI AB 12 34 56 C and 07700 900123."}
    )
    assert tools.final is not None
    assert "AB 12" not in tools.final.reply
    assert "07700" not in tools.final.reply


def test_the_reason_for_leaving_is_visible_to_the_people_team_only(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    other = tools_for(graph, policies, TOM).execute("get_hr_record", {"user": "harry.dunn"})
    assert "reason" not in other["record"]
    assert other["record"]["legalHold"] is True
    people = tools_for(graph, policies, HANNAH).execute("get_hr_record", {"user": "harry.dunn"})
    assert people["record"]["reason"] == "redundancy"
