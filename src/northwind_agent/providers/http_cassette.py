"""Record and replay of OpenAI-style HTTP calls at the transport layer (ADR-0029).

Agent Framework makes its own HTTP calls, so recording has to sit beneath it. The cassette key is
the hash of the method, path, query and JSON body: the host and all headers are excluded, so an
API key can never be part of a key or of a stored file. Only 2xx responses are cached; a 429 or
a server error passes through uncached. A replay miss raises CassetteMiss ("re-record required").
"""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx2 as httpx  # the HTTP client of the OpenAI SDK 3.x

from northwind_agent.evals.cassette import CassetteMiss, Mode, _reject_credentials, request_hash

Json = dict[str, Any]


def request_payload(request: httpx.Request) -> Json:
    try:
        body = json.loads(request.content) if request.content else None
    except ValueError:
        body = None
    return {
        "method": request.method,
        "path": request.url.path,
        "query": request.url.query.decode("utf-8"),
        "body": body,
    }


def _model_of(payload: Json) -> str:
    body = payload.get("body")
    return str(body.get("model", "")) if isinstance(body, dict) else ""


def _tokens_of(body: Any) -> int:
    usage = body.get("usage") if isinstance(body, dict) else None
    return int(usage.get("total_tokens", 0)) if isinstance(usage, dict) else 0


class CassetteTransport(httpx.AsyncBaseTransport):
    def __init__(
        self,
        directory: Path,
        mode: Mode,
        *,
        live: httpx.AsyncBaseTransport | None = None,
        guard: Callable[[str], None] | None = None,
        on_live: Callable[[str, int], None] | None = None,
    ) -> None:
        self.directory = directory
        self.mode = mode
        self._live = live if live is not None or mode is Mode.REPLAY else httpx.AsyncHTTPTransport()
        self._guard = guard
        self._on_live = on_live
        self.requests = 0
        self.hits = 0
        self.live_calls = 0

    def path_for(self, key: str) -> Path:
        return self.directory / f"{key}.json"

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        payload = request_payload(request)
        _reject_credentials(payload)
        key = request_hash(payload)
        path = self.path_for(key)
        self.requests += 1
        if self.mode is not Mode.REFRESH and path.exists():
            entry: Json = json.loads(path.read_text(encoding="utf-8"))
            self.hits += 1
            return httpx.Response(
                status_code=int(entry["response"]["status"]),
                json=entry["response"]["body"],
                request=request,
            )
        if self.mode is Mode.REPLAY or self._live is None:
            raise CassetteMiss(
                f"re-record required: no cassette for request {key[:12]} "
                f"(model={_model_of(payload)})"
            )
        model = _model_of(payload)
        if self._guard is not None:
            self._guard(model)
        response = await self._live.handle_async_request(request)
        content = await response.aread()
        self.live_calls += 1
        try:
            body: Any = json.loads(content) if content else None
        except ValueError:
            body = None
        if self._on_live is not None:
            self._on_live(model, _tokens_of(body))
        if 200 <= response.status_code < 300 and body is not None:
            self.directory.mkdir(parents=True, exist_ok=True)
            entry = {
                "request_sha256": key,
                "request": payload,
                "response": {"status": response.status_code, "body": body},
            }
            temp = path.with_suffix(".tmp")
            temp.write_text(
                json.dumps(entry, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
                encoding="utf-8",
                newline="\n",
            )
            temp.replace(path)
            return httpx.Response(status_code=response.status_code, json=body, request=request)
        headers = {k: v for k, v in response.headers.items() if k.lower() == "retry-after"}
        return httpx.Response(
            status_code=response.status_code, content=content, headers=headers, request=request
        )

    async def aclose(self) -> None:
        if self._live is not None:
            await self._live.aclose()
