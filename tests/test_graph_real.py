"""The Graph adapter against simulated responses (ADR-0054)."""

import json

import httpx2
import pytest

from northwind_agent.desk.graph_real import RealGraphReader, RealGroupWriter

PATH = "/v1.0/groups/11111111-2222-3333-4444-555555555555/members/$ref"
REF = {"@odata.id": "https://graph.microsoft.com/v1.0/directoryObjects/u1"}


def recorder(*statuses: int) -> tuple[list[httpx2.Request], httpx2.MockTransport]:
    seen: list[httpx2.Request] = []
    replies = list(statuses)

    def handle(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        status = replies.pop(0)
        if status == 204:
            return httpx2.Response(204)
        return httpx2.Response(status, json={"value": []}, headers={"Retry-After": "1"})

    return seen, httpx2.MockTransport(handle)


def test_a_read_waits_when_throttled_and_sends_the_token() -> None:
    seen, transport = recorder(429, 200)
    waits: list[float] = []
    reader = RealGraphReader(lambda: "t", transport, waits.append)
    assert reader.get("/v1.0/users", {"$top": "1"}) == (200, {"value": []})
    assert waits == [1.0]
    assert seen[0].headers["Authorization"] == "Bearer t"
    assert seen[0].url.host == "graph.microsoft.com"


@pytest.mark.parametrize("path", ["/beta/users", "https://evil.example/v1.0/x", "/v1.0/../x"])
def test_only_v1_paths_are_sent(path: str) -> None:
    seen, transport = recorder(200)
    with pytest.raises(ValueError, match="only"):
        RealGraphReader(lambda: "t", transport).get(path)
    assert seen == []


def test_an_approved_member_add_sends_only_the_reference() -> None:
    seen, transport = recorder(204)
    writer = RealGroupWriter(lambda: "t", lambda _: True, transport)
    body = {**REF, "x_mock": {"end_date": None}}
    assert writer.post(PATH, body, approval_request_id="APR-1")[0] == 204
    assert json.loads(seen[0].content) == REF


@pytest.mark.parametrize(
    ("approved", "path", "end_date", "status"),
    [
        (False, PATH, None, 403),
        (True, "/v1.0/invitations", None, 501),
        (True, PATH, "2027-01-31", 501),
    ],
)
def test_refused_writes_never_reach_graph(
    approved: bool, path: str, end_date: str | None, status: int
) -> None:
    seen, transport = recorder(204)
    writer = RealGroupWriter(lambda: "t", lambda _: approved, transport)
    body = {**REF, "x_mock": {"end_date": end_date}}
    assert writer.post(path, body, approval_request_id="APR-1")[0] == status
    assert seen == []


def test_a_write_is_not_repeated_after_a_server_error() -> None:
    seen, transport = recorder(503)
    writer = RealGroupWriter(lambda: "t", lambda _: True, transport)
    assert writer.post(PATH, REF, approval_request_id="APR-1")[0] == 503
    assert len(seen) == 1
