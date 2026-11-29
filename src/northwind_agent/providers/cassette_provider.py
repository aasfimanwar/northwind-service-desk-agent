"""Record/replay wrapper around any Provider (ADR-0007, ADR-0021).

In REPLAY mode the inner provider is never needed. A live call (RECORD or REFRESH) first checks
the hard daily limits, then records the request and its token usage in the quota tracker.
Replayed answers cost nothing and are never counted.
"""

from collections.abc import Callable

from northwind_agent.evals.cassette import Cassette
from northwind_agent.evals.quota import QuotaTracker, today_utc
from northwind_agent.providers.types import ChatRequest, ChatResponse, Json, Provider


class CassetteProvider:
    def __init__(
        self,
        cassette: Cassette,
        inner: Provider | None = None,
        *,
        tracker: QuotaTracker | None = None,
        day: Callable[[], str] = today_utc,
    ) -> None:
        self._cassette = cassette
        self._inner = inner
        self._tracker = tracker
        self._day = day

    def complete(self, request: ChatRequest) -> ChatResponse:
        def live(_payload: Json) -> Json:
            if self._inner is None:
                raise RuntimeError("no live provider configured for this cassette")
            if self._tracker is not None:
                self._tracker.check_call(request.provider, request.model, self._day())
            response = self._inner.complete(request)
            if self._tracker is not None:
                self._tracker.record(
                    request.provider,
                    request.model,
                    self._day(),
                    requests=1,
                    tokens=response.usage.total,
                )
            return response.to_json()

        return ChatResponse.from_json(self._cassette.call(request.to_json(), live))
