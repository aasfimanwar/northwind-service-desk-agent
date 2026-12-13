import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from northwind_agent.mock_graph.app import create_app
from northwind_agent.mock_graph.filters import FilterError, matches, parse_filter
from northwind_agent.mock_graph.store import Store, load_store

ROOT = Path(__file__).resolve().parent.parent
TOM = "tom.hargreaves@northwind.example"
CEO = "amanda.sterling@northwind.example"
GENERATED_USERS = ROOT / "data" / "generated" / "users.jsonl"


@pytest.fixture(scope="module")
def store() -> Store:
    return load_store(ROOT, include_generated=False)


@pytest.fixture(scope="module")
def client(store: Store) -> TestClient:
    return TestClient(create_app(store))


def get_ok(client: TestClient, path: str, params: dict[str, str | int] | None = None) -> Any:
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def upns(body: Any) -> list[str]:
    return [u["userPrincipalName"] for u in body["value"]]


# ---- clock ---------------------------------------------------------------------------
def test_clock_is_the_synthetic_clock(client: TestClient) -> None:
    assert get_ok(client, "/mock/clock")["now"] == "2026-12-01T09:00:00Z"


# ---- users ---------------------------------------------------------------------------
def test_user_lookup_by_upn_is_case_insensitive_and_by_id(client: TestClient) -> None:
    body = get_ok(client, "/v1.0/users/AMANDA.STERLING@northwind.example")
    assert body["userPrincipalName"] == CEO
    assert body["jobTitle"] == "Chief Executive Officer"
    assert get_ok(client, f"/v1.0/users/{body['id']}")["userPrincipalName"] == CEO


def test_unknown_user_returns_a_graph_style_404(client: TestClient) -> None:
    response = client.get("/v1.0/users/nobody@northwind.example")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "Request_ResourceNotFound"


def test_manager_chain_ends_at_the_ceo(client: TestClient) -> None:
    chain = [TOM]
    for _ in range(10):
        response = client.get(f"/v1.0/users/{chain[-1]}/manager")
        if response.status_code == 404:
            break
        assert response.status_code == 200
        chain.append(response.json()["userPrincipalName"])
    else:
        pytest.fail("manager chain did not terminate")
    assert chain[-1] == CEO
    assert len(chain) > 1


def test_filter_and_startswith(client: TestClient) -> None:
    both = get_ok(
        client, "/v1.0/users", {"$filter": "department eq 'Executive' and country eq 'GB'"}
    )
    assert CEO in upns(both)
    starts = get_ok(client, "/v1.0/users", {"$filter": "startswith(displayName,'amanda')"})
    assert CEO in upns(starts)


def test_unsupported_filters_are_rejected_not_ignored(client: TestClient) -> None:
    for expr in ["jobTitle gt 'a'", "band eq 'L9'", "department eq Executive"]:
        response = client.get("/v1.0/users", params={"$filter": expr})
        assert response.status_code == 400, expr
        assert response.json()["error"]["code"] == "Request_UnsupportedQuery"


def test_top_is_validated(client: TestClient) -> None:
    response = client.get("/v1.0/users", params={"$top": 0})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "Request_BadRequest"


# ---- groups --------------------------------------------------------------------------
def platform_dev_group(client: TestClient) -> Any:
    body = get_ok(client, "/v1.0/groups", {"$filter": "displayName eq 'SG-Eng-Platform-Dev'"})
    assert len(body["value"]) == 1
    return body["value"][0]


def test_group_owners_and_members(client: TestClient) -> None:
    group = platform_dev_group(client)
    owners = get_ok(client, f"/v1.0/groups/{group['id']}/owners")
    assert upns(owners) == ["sarah.whitfield@northwind.example"]
    members = upns(get_ok(client, f"/v1.0/groups/{group['id']}/members"))
    assert {TOM, "sam.jordan@northwind.example", "arjun.mehta@northwind.example"} <= set(members)


def test_paging_follows_next_link_and_covers_all_members(client: TestClient, store: Store) -> None:
    group = platform_dev_group(client)
    page = get_ok(client, f"/v1.0/groups/{group['id']}/members", {"$top": 2})
    assert len(page["value"]) == 2
    assert "@odata.nextLink" in page
    seen = upns(page)
    while "@odata.nextLink" in page:
        page = get_ok(client, page["@odata.nextLink"])
        seen += upns(page)
    expected = [u["upn"] for u in store.member_users(store.groups_by_id[group["id"]])]
    assert seen == expected


# ---- sites ---------------------------------------------------------------------------
def test_site_search_returns_sharing_setting_in_x_mock(client: TestClient) -> None:
    body = get_ok(client, "/v1.0/sites", {"search": "Finance"})
    site = next(s for s in body["value"] if s["name"] == "Finance-Restricted")
    assert site["x_mock"]["externalSharing"] == "Disabled"
    assert site["x_mock"]["owners"] == ["elena.rossi@northwind.example"]
    assert get_ok(client, f"/v1.0/sites/{site['id']}")["name"] == "Finance-Restricted"


# ---- devices and sign-ins -------------------------------------------------------------
def test_noncompliant_device_is_reported(client: TestClient) -> None:
    body = get_ok(
        client,
        "/v1.0/deviceManagement/managedDevices",
        {"$filter": "deviceName eq 'NW-LT-TH01'"},
    )
    assert [d["complianceState"] for d in body["value"]] == ["noncompliant"]


def test_last_sync_is_computed_from_the_synthetic_clock(client: TestClient) -> None:
    body = get_ok(
        client,
        "/v1.0/deviceManagement/managedDevices",
        {"$filter": "userPrincipalName eq 'priya.nair@northwind.example'"},
    )
    device = next(d for d in body["value"] if d["deviceName"] == "NW-LT-PN01")
    assert device["complianceState"] == "compliant"
    assert device["lastSyncDateTime"] == "2026-12-01T09:00:00Z"


def test_signins_are_newest_first_and_show_the_block(client: TestClient) -> None:
    body = get_ok(client, "/v1.0/auditLogs/signIns", {"$filter": f"userPrincipalName eq '{TOM}'"})
    times = [s["createdDateTime"] for s in body["value"]]
    assert times == sorted(times, reverse=True)
    blocked = next(s for s in body["value"] if s["id"] == "SI-0001")
    assert blocked["status"]["errorCode"] == 53000


# ---- non-Graph mocks -------------------------------------------------------------------
def test_hr_records(client: TestClient) -> None:
    callum = get_ok(client, "/mock/hr/records/callum.reid@northwind.example")
    assert callum["status"] == "active"
    assert callum["trainingComplete"] is False
    harry = get_ok(client, "/mock/hr/records/harry.dunn@northwind.example")
    assert harry["status"] == "leaver"
    assert harry["legalHold"] is True
    assert client.get("/mock/hr/records/nobody@northwind.example").status_code == 404


def test_tickets(client: TestClient) -> None:
    assert get_ok(client, "/mock/itsm/tickets/INC-88102")["status"] == "open"
    assert client.get("/mock/itsm/tickets/INC-00000").status_code == 404


# ---- read-only -----------------------------------------------------------------------
def test_write_methods_are_not_available(client: TestClient) -> None:
    assert client.post("/v1.0/users", json={}).status_code == 405
    assert client.patch(f"/v1.0/users/{TOM}", json={}).status_code == 405
    assert client.delete(f"/v1.0/users/{TOM}").status_code == 405


# ---- filter parser -------------------------------------------------------------------
def test_filter_parser_handles_quotes_and_and_inside_values() -> None:
    clauses = parse_filter(
        "displayName eq 'O''Neil and Sons' and department eq 'Sales'",
        {"displayName", "department"},
    )
    assert [c.value for c in clauses] == ["O'Neil and Sons", "Sales"]
    record = {"displayName": "o'neil AND sons", "department": "SALES"}
    assert matches(record, clauses, {"displayName": "displayName", "department": "department"})


def test_filter_parser_rejects_unknown_syntax() -> None:
    with pytest.raises(FilterError):
        parse_filter("a eq 'x' or b eq 'y'", {"a", "b"})
    with pytest.raises(FilterError):
        parse_filter("", {"a"})


# ---- store consistency ---------------------------------------------------------------
def test_fixture_store_is_consistent(store: Store) -> None:
    assert len(store.users) == len(store.users_by_upn) == len(store.users_by_id)
    for user in store.users:
        if user.get("managerUpn"):
            assert user["managerUpn"].casefold() in store.users_by_upn
    for group in store.groups:
        for owner in group.get("owners", []):
            assert owner.casefold() in store.users_by_upn
    assert store.unsupported_rules == []


@pytest.mark.skipif(
    not GENERATED_USERS.exists(), reason="generated data not present; run tools/gen_company.py"
)
def test_full_dataset_is_consistent() -> None:
    full = load_store(ROOT)
    manifest = json.loads((ROOT / "data" / "MANIFEST.json").read_text(encoding="utf-8"))
    people = json.loads((ROOT / "data" / "fixtures" / "people.json").read_text(encoding="utf-8"))
    assert len(full.users) == manifest["files"]["users.jsonl"]["records"] + len(people)
    assert len(full.users_by_upn) == len(full.users)
    assert full.unsupported_rules == []
    for group in full.groups:
        assert all(u.casefold() in full.users_by_upn for u in full.members_of(group))


@pytest.mark.skipif(
    not GENERATED_USERS.exists(), reason="generated data not present; run tools/gen_company.py"
)
def test_dynamic_location_groups_contain_everyone_matching_the_rule() -> None:
    full = load_store(ROOT)
    checked = 0
    for group in full.groups:
        rule = group.get("membershipRule") or ""
        if "officeLocation" not in rule:
            continue
        location = rule.split('"')[1]
        expected = {u["upn"] for u in full.users if u.get("officeLocation") == location}
        assert expected, rule
        assert expected <= set(full.members_of(group)), rule
        checked += 1
    assert checked > 0


def test_clock_comes_from_company_json(store: Store) -> None:
    assert store.clock_from_company
    assert store.company["now"] == "2026-12-01T09:00:00Z"


def test_filter_by_mail_finds_guests_and_employees(client: TestClient) -> None:
    guest = get_ok(
        client, "/v1.0/users", {"$filter": "mail eq 'alex.meyer@contoso-partners.example'"}
    )
    assert len(guest["value"]) == 1
    assert guest["value"][0]["userType"] == "Guest"
    employee = get_ok(client, "/v1.0/users", {"$filter": f"mail eq '{TOM}'"})
    assert upns(employee) == [TOM]


def test_search_finds_groups_and_users_by_substring(client: TestClient) -> None:
    groups = get_ok(client, "/v1.0/groups", {"search": "PLATFORM"})
    assert "SG-Eng-Platform-Dev" in [g["displayName"] for g in groups["value"]]
    users = get_ok(client, "/v1.0/users", {"search": "emily"})
    assert "emily.walsh@northwind.example" in upns(users)
    assert get_ok(client, "/v1.0/users", {"search": "zzzzqqq"})["value"] == []
