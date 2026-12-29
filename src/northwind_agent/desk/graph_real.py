"""Real Microsoft Graph transport (ADR-0054). Tested against simulated responses only.

Reading and writing use separate tokens so that each app registration holds only what it
needs: User.Read.All and Group.Read.All to read, GroupMember.ReadWrite.All to add a member.
Not wired into the application: the gate also needs group classification, owners and HR
data that Graph does not hold.
"""

import re
import time
from collections.abc import Callable, Mapping
from typing import Any

import httpx2

Json = dict[str, Any]
BASE = "https://graph.microsoft.com"
MEMBER_ADD = re.compile(r"/v1\.0/groups/[0-9a-fA-F-]{36}/members/\$ref")
RETRY_STATUS = {429, 503, 504}
MAX_TRIES = 3
MAX_WAIT = 30.0


def _client(transport: httpx2.BaseTransport | None) -> httpx2.Client:
    return httpx2.Client(base_url=BASE, transport=transport, timeout=15, follow_redirects=False)


def _send(
    client: httpx2.Client,
    method: str,
    path: str,
    token: str,
    sleep: Callable[[float], None],
    **options: Any,
) -> tuple[int, Json]:
    if not path.startswith("/v1.0/") or ".." in path or "://" in path:
        raise ValueError("only /v1.0/ Graph paths are allowed")
    headers = {"Authorization": f"Bearer {token}"}
    for attempt in range(1, MAX_TRIES + 1):
        response = client.request(method, path, headers=headers, **options)
        # a write is repeated only when Graph says it was not processed
        repeatable = response.status_code == 429 or (
            method == "GET" and response.status_code in RETRY_STATUS
        )
        if not repeatable or attempt == MAX_TRIES:
            break
        wait = response.headers.get("Retry-After", "")
        sleep(min(float(wait) if wait.isdigit() else 2.0**attempt, MAX_WAIT))
    body: Json = response.json() if response.content else {}
    return response.status_code, body


class RealGraphReader:
    def __init__(
        self,
        token: Callable[[], str],
        transport: httpx2.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._token, self._sleep, self._client = token, sleep, _client(transport)

    def get(self, path: str, params: Mapping[str, str] | None = None) -> tuple[int, Json]:
        return _send(
            self._client, "GET", path, self._token(), self._sleep,
            params=dict(params) if params else None,
        )  # fmt: skip


class RealGroupWriter:
    """Adds a group member, and nothing else."""

    def __init__(
        self,
        token: Callable[[], str],
        is_authorised: Callable[[str], bool],
        transport: httpx2.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._token, self._sleep, self._client = token, sleep, _client(transport)
        self._is_authorised = is_authorised

    def post(
        self, path: str, body: Mapping[str, Any], *, approval_request_id: str
    ) -> tuple[int, Json]:
        if not self._is_authorised(approval_request_id):
            return 403, {"error": {"code": "not_approved"}}
        if not MEMBER_ADD.fullmatch(path):
            return 501, {"error": {"code": "write_not_supported"}}
        # Graph does not expire a membership by itself: refuse rather than grant it for ever
        if (body.get("x_mock") or {}).get("end_date"):
            return 501, {"error": {"code": "end_date_not_supported"}}
        payload = {"@odata.id": body["@odata.id"]}
        return _send(self._client, "POST", path, self._token(), self._sleep, json=payload)
