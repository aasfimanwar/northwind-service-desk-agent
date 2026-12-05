"""The write capability of the approval flow. The agent never receives this (ADR-0025)."""

from collections.abc import Callable, Mapping
from typing import Any, Protocol

from fastapi.testclient import TestClient

from northwind_agent.mock_graph.store import Store
from northwind_agent.mock_graph.writes import APPROVAL_HEADER, Ledger, create_writer_app

Json = dict[str, Any]


class GraphWriter(Protocol):
    def post(
        self, path: str, body: Mapping[str, Any], *, approval_request_id: str
    ) -> tuple[int, Json]: ...


class InProcessWriter:
    def __init__(self, store: Store, ledger: Ledger, is_authorised: Callable[[str], bool]) -> None:
        self._client = TestClient(create_writer_app(store, ledger, is_authorised))

    def post(
        self, path: str, body: Mapping[str, Any], *, approval_request_id: str
    ) -> tuple[int, Json]:
        response = self._client.post(
            path, json=dict(body), headers={APPROVAL_HEADER: approval_request_id}
        )
        payload: Json = response.json() if response.content else {}
        return response.status_code, payload
