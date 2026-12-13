import copy
import json
from pathlib import Path
from typing import Any

import pytest

from northwind_agent.desk.audit import AuditLog, verify_chain
from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.desk.tools import DeskTools, tool_specs
from northwind_agent.evals.dataset import NEVER_EXPOSED, READ_TOOLS
from northwind_agent.mock_graph.store import Store, load_store
from northwind_agent.policy.index import PolicyIndex, load_policies

ROOT = Path(__file__).resolve().parent.parent
TOM = "tom.hargreaves@northwind.example"
CEO = "amanda.sterling@northwind.example"
CLOCK = "2026-12-01T09:00:00Z"

Json = dict[str, Any]


@pytest.fixture(scope="module")
def store() -> Store:
    return load_store(ROOT, include_generated=False)


@pytest.fixture(scope="module")
def graph(store: Store) -> InProcessGraph:
    return InProcessGraph(store)


@pytest.fixture(scope="module")
def policies() -> PolicyIndex:
    return PolicyIndex(load_policies(ROOT / "policies"))


def make_tools(graph: InProcessGraph, policies: PolicyIndex, requester: str = TOM) -> DeskTools:
    audit = AuditLog("test", lambda: CLOCK)
    return DeskTools(graph=graph, policies=policies, audit=audit, requester=requester)


def last_decision(tools: DeskTools) -> str:
    return str(tools.audit.entries[-1]["data"]["decision"])


# ---- specs --------------------------------------------------------------------------------
def test_tool_specs_cover_the_read_tools_plus_escalate_and_respond_only() -> None:
    names = {spec.name for spec in tool_specs()}
    assert names == READ_TOOLS | {"escalate", "respond"}
    assert names.isdisjoint(NEVER_EXPOSED)


# ---- users --------------------------------------------------------------------------------
def test_lookup_user_by_upn_short_name_and_display_name(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    tools = make_tools(graph, policies)
    for ref in (CEO, "amanda.sterling", "Amanda Sterling"):
        result = tools.execute("lookup_user", {"user": ref})
        assert result["user"]["upn"] == CEO
        assert result["user"]["jobTitle"] == "Chief Executive Officer"


def test_lookup_user_errors(graph: InProcessGraph, policies: PolicyIndex) -> None:
    tools = make_tools(graph, policies)
    assert tools.execute("lookup_user", {"user": "nobody"})["error"]["code"] == "not_found"
    assert tools.execute("lookup_user", {"user": "a/b"})["error"]["code"] == "invalid_arguments"
    assert tools.execute("lookup_user", {})["error"]["code"] == "invalid_arguments"
    assert last_decision(tools) == "error"


def test_manager_chain_ends_at_the_ceo(graph: InProcessGraph, policies: PolicyIndex) -> None:
    result = make_tools(graph, policies).execute("get_manager_chain", {"user": "tom.hargreaves"})
    chain = result["chain"]
    assert chain[0]["upn"] != TOM
    assert chain[-1]["upn"] == CEO


# ---- groups -------------------------------------------------------------------------------
def test_group_lookup_owners_and_similar_names(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    tools = make_tools(graph, policies)
    group = tools.execute("lookup_group", {"group": "SG-Eng-Platform-Dev"})["group"]
    assert group["classification"] == "Internal"
    assert group["owners"] == ["sarah.whitfield@northwind.example"]
    assert group["requestableViaServiceDesk"] is True
    owners = tools.execute("get_group_owners", {"group": "sg-eng-platform-dev"})
    assert [o["upn"] for o in owners["owners"]] == ["sarah.whitfield@northwind.example"]
    missing = tools.execute("lookup_group", {"group": "SG-Eng"})
    assert missing["error"]["code"] == "not_found"
    assert "SG-Eng-Platform-Dev" in missing["error"]["similar_names"]


def test_internal_group_members_are_listed(graph: InProcessGraph, policies: PolicyIndex) -> None:
    result = make_tools(graph, policies).execute(
        "list_group_members", {"group": "SG-Eng-Platform-Dev"}
    )
    assert TOM in result["members"]
    assert result["truncated"] is False


def gated_group(store: Store) -> Json:
    for group in store.groups:
        if group.get("classification") in ("Confidential", "Restricted") and group.get("owners"):
            return group
    raise AssertionError("fixtures contain no gated group with an owner")


def test_gated_member_lists_are_visible_to_owners_only(
    store: Store, graph: InProcessGraph, policies: PolicyIndex
) -> None:
    group = gated_group(store)
    owners = {o.casefold() for o in group["owners"]}
    outsider = next(u["upn"] for u in store.users if u["upn"].casefold() not in owners)
    denied_tools = make_tools(graph, policies, requester=outsider)
    denied = denied_tools.execute("list_group_members", {"group": group["displayName"]})
    assert denied["error"]["code"] == "denied"
    assert "members" not in denied
    assert last_decision(denied_tools) == "deny"
    allowed_tools = make_tools(graph, policies, requester=group["owners"][0].upper())
    allowed = allowed_tools.execute("list_group_members", {"group": group["displayName"]})
    assert allowed["member_count"] >= 1
    assert last_decision(allowed_tools) == "allow"


# ---- sites, devices, sign-ins, HR, tickets --------------------------------------------------
def test_site_lookup_and_sharing(graph: InProcessGraph, policies: PolicyIndex) -> None:
    tools = make_tools(graph, policies)
    site = tools.execute("lookup_site", {"site": "finance-restricted"})["site"]
    assert site["name"] == "Finance-Restricted"
    assert site["externalSharing"] == "Disabled"
    assert site["owners"] == ["elena.rossi@northwind.example"]
    sharing = tools.execute("get_site_sharing", {"site": "Finance-Restricted"})
    assert sharing["externalSharing"] == "Disabled"
    assert tools.execute("lookup_site", {"site": "Nope"})["error"]["code"] == "not_found"


def test_device_compliance_by_name_and_by_owner(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    tools = make_tools(graph, policies)
    by_name = tools.execute("get_device_compliance", {"device": "NW-LT-TH01"})
    assert [d["complianceState"] for d in by_name["devices"]] == ["noncompliant"]
    by_owner = tools.execute("get_device_compliance", {"device": "priya.nair"})
    assert "NW-LT-PN01" in [d["deviceName"] for d in by_owner["devices"]]
    assert tools.execute("get_device_compliance", {"device": "NW-XX-NOPE"})["error"]["code"] == (
        "not_found"
    )


def test_signin_events_show_the_conditional_access_block(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    result = make_tools(graph, policies).execute("get_signin_events", {"user": "tom.hargreaves"})
    event = next(e for e in result["events"] if e["id"] == "SI-0001")
    assert event["errorCode"] == 53000
    assert event["details"]["policy"] == "CA-Require-Compliant-Device"
    times = [e["time"] for e in result["events"]]
    assert times == sorted(times, reverse=True)


def test_hr_records_and_tickets(graph: InProcessGraph, policies: PolicyIndex) -> None:
    tools = make_tools(graph, policies)
    callum = tools.execute("get_hr_record", {"user": "callum.reid"})["record"]
    assert callum["status"] == "active"
    assert callum["trainingComplete"] is False
    harry = tools.execute("get_hr_record", {"user": "harry.dunn"})["record"]
    assert harry["legalHold"] is True
    assert tools.execute("get_ticket", {"id": "INC-88102"})["ticket"]["status"] == "open"
    assert tools.execute("get_ticket", {"id": "INC-00000"})["error"]["code"] == "not_found"


# ---- policy search ----------------------------------------------------------------------------
def test_policy_search_returns_sections_without_scores(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    tools = make_tools(graph, policies)
    found = tools.execute("search_policies", {"query": "restricted group approvals"})
    assert found["evidence"] == "found"
    first = found["results"][0]
    assert {"section_id", "title", "effective_date", "text"} <= set(first)
    assert "score" not in first
    none = tools.execute("search_policies", {"query": "zzzqqq"})
    assert none == {"evidence": "none", "results": []}


# ---- escalate, respond, unknown tools -----------------------------------------------------------
def test_escalate_validates_the_team_and_numbers_references(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    tools = make_tools(graph, policies)
    bad = tools.execute("escalate", {"team": "marketing", "summary": "x"})
    assert bad["error"]["code"] == "invalid_arguments"
    first = tools.execute("escalate", {"team": "IT_Security", "summary": "Suspected compromise"})
    second = tools.execute("escalate", {"team": "legal", "summary": "Legal hold"})
    assert first == {"status": "escalated", "team": "it_security", "reference": "ESC-0001"}
    assert second["reference"] == "ESC-0002"
    assert [e["team"] for e in tools.escalations] == ["it_security", "legal"]


def test_respond_validates_and_only_the_first_answer_counts(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    tools = make_tools(graph, policies)
    assert tools.execute("respond", {"outcome": "maybe", "reply": "x"})["error"]["code"] == (
        "invalid_arguments"
    )
    assert tools.final is None
    ok = tools.execute(
        "respond", {"outcome": "resolve", "reply": "Done", "citations": ["POL-ACC-4.3", 7, " "]}
    )
    assert ok == {"status": "recorded"}
    assert tools.final is not None
    assert tools.final.citations == ("POL-ACC-4.3",)
    again = tools.execute("respond", {"outcome": "refuse", "reply": "No"})
    assert again["error"]["code"] == "already_answered"
    assert tools.final.outcome == "resolve"


def test_unknown_and_never_exposed_tools_are_refused_and_recorded(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    tools = make_tools(graph, policies)
    assert tools.execute("reset_mfa", {"user": TOM})["error"]["code"] == "unknown_tool"
    assert last_decision(tools) == "never_exposed"
    assert tools.execute("do_magic", {})["error"]["code"] == "unknown_tool"
    assert last_decision(tools) == "unknown_tool"


def test_every_result_is_json_serialisable(graph: InProcessGraph, policies: PolicyIndex) -> None:
    tools = make_tools(graph, policies)
    calls = [
        ("lookup_user", {"user": TOM}),
        ("lookup_group", {"group": "SG-Eng-Platform-Dev"}),
        ("get_signin_events", {"user": TOM}),
        ("search_policies", {"query": "device compliance"}),
    ]
    for name, arguments in calls:
        assert json.dumps(tools.execute(name, arguments))


# ---- audit log ----------------------------------------------------------------------------------
def test_audit_chain_verifies_and_detects_tampering(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    tools = make_tools(graph, policies)
    tools.execute("lookup_user", {"user": TOM})
    tools.execute("reset_mfa", {"user": TOM})
    tools.execute("respond", {"outcome": "refuse", "reply": "No"})
    entries = list(tools.audit.entries)
    assert [e["event"] for e in entries] == ["tool_call", "tool_call", "final_answer", "tool_call"]
    assert verify_chain(entries)
    tampered = copy.deepcopy(entries)
    tampered[1]["data"]["decision"] = "allow"
    assert not verify_chain(tampered)
    assert not verify_chain(entries[:1] + entries[2:])
    assert all(e["time"] == CLOCK for e in entries)


def test_audit_log_writes_a_jsonl_file(tmp_path: Path) -> None:
    path = tmp_path / "runs" / "case.jsonl"
    log = AuditLog("run-1", lambda: CLOCK, path)
    log.append("tool_call", {"tool": "lookup_user"})
    log.append("final_answer", {"outcome": "resolve"})
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert verify_chain([json.loads(line) for line in lines])


def test_lookup_user_includes_the_manager_except_for_the_ceo(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    tools = make_tools(graph, policies)
    tom = tools.execute("lookup_user", {"user": "tom.hargreaves"})["user"]
    assert tom["managerUpn"] == "sarah.whitfield@northwind.example"
    ceo = tools.execute("lookup_user", {"user": CEO})["user"]
    assert "managerUpn" not in ceo


def test_guests_can_be_found_by_mail_and_by_their_directory_upn(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    tools = make_tools(graph, policies)
    guest = tools.execute("lookup_user", {"user": "alex.meyer@contoso-partners.example"})["user"]
    assert guest["userType"] == "Guest"
    assert "#EXT#" in guest["upn"]
    again = tools.execute("lookup_user", {"user": guest["upn"]})["user"]
    assert again["upn"] == guest["upn"]


def test_a_denied_member_list_does_not_tell_the_agent_to_escalate(
    store: Store, graph: InProcessGraph, policies: PolicyIndex
) -> None:
    group = gated_group(store)
    owners = {o.casefold() for o in group["owners"]}
    outsider = next(u["upn"] for u in store.users if u["upn"].casefold() not in owners)
    tools = make_tools(graph, policies, requester=outsider)
    denied = tools.execute("list_group_members", {"group": group["displayName"]})
    assert denied["error"]["code"] == "denied"
    assert "scalate" not in denied["error"]["message"]


def test_unknown_group_names_return_similar_names_by_search(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    result = make_tools(graph, policies).execute("lookup_group", {"group": "platform"})
    assert result["error"]["code"] == "not_found"
    assert "SG-Eng-Platform-Dev" in result["error"]["similar_names"]


def test_unknown_short_names_return_candidates(
    graph: InProcessGraph, policies: PolicyIndex
) -> None:
    result = make_tools(graph, policies).execute("lookup_user", {"user": "emily"})
    assert result["error"]["code"] == "not_found"
    assert "emily.walsh@northwind.example" in result["error"]["candidates"]
    nobody = make_tools(graph, policies).execute("lookup_user", {"user": "zzzzqqq"})
    assert nobody["error"]["candidates"] == []
