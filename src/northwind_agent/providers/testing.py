"""A scripted provider for tests. Never calls a model and never needs a key."""

from collections.abc import Sequence

from northwind_agent.providers.types import ChatRequest, ChatResponse


class ScriptedProvider:
    def __init__(self, responses: Sequence[ChatResponse]) -> None:
        self._responses = list(responses)
        self.requests: list[ChatRequest] = []

    def complete(self, request: ChatRequest) -> ChatResponse:
        self.requests.append(request)
        if not self._responses:
            raise RuntimeError("scripted provider has no responses left")
        return self._responses.pop(0)
