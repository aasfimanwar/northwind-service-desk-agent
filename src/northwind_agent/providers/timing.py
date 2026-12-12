"""A transport wrapper that records how long each live request took (ADR-0031).

It sits beneath the cassette, around the real network call only, so the durations exclude the
pacing waits that the quota guard adds before a request.
"""

import time

import httpx2 as httpx  # the HTTP client of the OpenAI SDK 3.x


class TimingTransport(httpx.AsyncBaseTransport):
    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self._inner = inner
        self.durations: list[float] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        started = time.perf_counter()
        response = await self._inner.handle_async_request(request)
        await response.aread()
        self.durations.append(time.perf_counter() - started)
        return response

    async def aclose(self) -> None:
        await self._inner.aclose()
