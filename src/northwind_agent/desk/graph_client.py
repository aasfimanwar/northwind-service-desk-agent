"""How the tool layer reaches the directory: an in-process call to the mock Graph app."""

from collections.abc import Mapping
from typing import Any, Protocol

from fastapi.testclient import TestClient

from northwind_agent.mock_graph.app import create_app
from northwind_agent.mock_graph.store import Store

Json = dict[str, Any]


class GraphGet(Protocol):
    def get(self, path: str, params: Mapping[str, str] | None = None) -> tuple[int, Json]: ...


class InProcessGraph:
    """Calls the mock Graph app without opening a port or starting a second process."""

    def __init__(self, store: Store) -> None:
        self._client = TestClient(create_app(store))

    def get(self, path: str, params: Mapping[str, str] | None = None) -> tuple[int, Json]:
        response = self._client.get(path, params=dict(params) if params else None)
        body: Json = response.json()
        return response.status_code, body
