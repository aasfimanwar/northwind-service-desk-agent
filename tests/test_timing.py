import asyncio

import httpx2 as httpx

from northwind_agent.providers.timing import TimingTransport


def test_timing_transport_records_one_duration_per_request_and_passes_responses_through() -> None:
    inner = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"path": request.url.path})
    )
    timing = TimingTransport(inner)

    async def go() -> list[str]:
        async with httpx.AsyncClient(transport=timing, base_url="https://a.test") as client:
            first = await client.get("/x")
            second = await client.get("/y")
            return [first.json()["path"], second.json()["path"]]

    assert asyncio.run(go()) == ["/x", "/y"]
    assert len(timing.durations) == 2
    assert all(duration >= 0 for duration in timing.durations)
