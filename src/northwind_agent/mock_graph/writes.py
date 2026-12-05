"""Write side of the mock tenant, for the approval flow only (ADR-0025).

This is a separate FastAPI app from the read-only one the agent uses. Every write needs an
`X-Approval-Request` header naming a request that the workflow reports as executing, so a
caller holding the writer but no approved request cannot change anything. /v1.0 routes are
Graph-shaped; /mock routes are stand-ins for systems that Graph does not cover.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from northwind_agent.mock_graph.app import GraphError
from northwind_agent.mock_graph.store import Json, Store

APPROVAL_HEADER = "x-approval-request"
GUEST_LIFETIME_DAYS = 90


@dataclass
class Ledger:
    """Every change made through the writer, in order, with the approval request id."""

    entries: list[Json] = field(default_factory=list)

    def add(self, op: str, approval_request: str, **details: Any) -> Json:
        entry: Json = {
            "seq": len(self.entries) + 1,
            "op": op,
            "approval_request": approval_request,
            **details,
        }
        self.entries.append(entry)
        return entry


async def _json(request: Request) -> Json:
    try:
        data = await request.json()
    except ValueError:
        raise GraphError(400, "Request_BadRequest", "The request body must be JSON.") from None
    if not isinstance(data, dict):
        raise GraphError(400, "Request_BadRequest", "The request body must be a JSON object.")
    return data


def _need(data: Json, key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise GraphError(400, "Request_BadRequest", f"'{key}' is required.")
    return value.strip()


def create_writer_app(
    store: Store, ledger: Ledger, is_authorised: Callable[[str], bool]
) -> FastAPI:
    app = FastAPI(
        title="Northwind mock tenant (writes)", docs_url=None, redoc_url=None, openapi_url=None
    )

    @app.exception_handler(GraphError)
    async def graph_error_handler(_request: Request, exc: GraphError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status, content={"error": {"code": exc.code, "message": exc.message}}
        )

    def authorise(request: Request) -> str:
        approval = request.headers.get(APPROVAL_HEADER, "").strip()
        if not approval or not is_authorised(approval):
            raise GraphError(
                403,
                "Authorization_RequestDenied",
                "Writes need an approval request that is being executed.",
            )
        return approval

    @app.post("/v1.0/groups/{group_id}/members/$ref", response_model=None)
    async def add_member(group_id: str, request: Request) -> Response:
        approval = authorise(request)
        data = await _json(request)
        user_id = _need(data, "@odata.id").rstrip("/").rsplit("/", 1)[-1]
        group = store.groups_by_id.get(group_id)
        user = store.users_by_id.get(user_id)
        if group is None or user is None:
            raise GraphError(404, "Request_ResourceNotFound", "Group or user not found.")
        if group.get("membershipRule"):
            raise GraphError(
                400, "Request_BadRequest", "Members of a dynamic group cannot be added directly."
            )
        members = store.explicit_members.setdefault(str(group["displayName"]).casefold(), set())
        if any(m.casefold() == str(user["upn"]).casefold() for m in members):
            raise GraphError(
                400,
                "Request_BadRequest",
                "One or more added object references already exist for the following "
                "modified properties: 'members'.",
            )
        members.add(str(user["upn"]))
        extras: Json = data.get("x_mock") or {}
        ledger.add(
            "group_member_added",
            approval,
            group=group["displayName"],
            user=user["upn"],
            end_date=extras.get("end_date"),
        )
        return Response(status_code=204)

    @app.post("/v1.0/invitations", response_model=None)
    async def invite(request: Request) -> JSONResponse:
        approval = authorise(request)
        data = await _json(request)
        email = _need(data, "invitedUserEmailAddress")
        if "@" not in email:
            raise GraphError(400, "Request_BadRequest", "Invalid email address.")
        if any(str(u.get("mail", "")).casefold() == email.casefold() for u in store.users):
            raise GraphError(400, "Request_BadRequest", "A user with this email already exists.")
        upn = f"{email.replace('@', '_')}#EXT#@{store.domain}"
        extras: Json = data.get("x_mock") or {}
        created = store.clock.date()
        record: Json = {
            "id": str(uuid.uuid5(uuid.NAMESPACE_URL, upn)),
            "upn": upn,
            "displayName": email.partition("@")[0],
            "mail": email,
            "jobTitle": "External guest",
            "department": "External",
            "officeLocation": "n/a",
            "country": None,
            "accountEnabled": True,
            "userType": "Guest",
            "managerUpn": None,
            "sponsorUpn": extras.get("sponsor"),
            "createdDate": created.isoformat(),
            "expiryDate": (created + timedelta(days=GUEST_LIFETIME_DAYS)).isoformat(),
            "fixture": False,
        }
        store.users.append(record)
        store.users_by_id[record["id"]] = record
        store.users_by_upn[upn.casefold()] = record
        store.rule_index.setdefault(("department", "external"), []).append(upn)
        ledger.add(
            "guest_invited",
            approval,
            email=email,
            site=extras.get("site"),
            sponsor=extras.get("sponsor"),
            nda=extras.get("nda"),
        )
        return JSONResponse(
            status_code=201,
            content={
                "id": record["id"],
                "invitedUserEmailAddress": email,
                "status": "PendingAcceptance",
                "invitedUser": {"id": record["id"], "userPrincipalName": upn},
            },
        )

    @app.post("/mock/entra/guests/renew", response_model=None)
    async def renew(request: Request) -> JSONResponse:
        approval = authorise(request)
        data = await _json(request)
        ref = _need(data, "guest").casefold()
        guest = store.users_by_upn.get(ref) or next(
            (u for u in store.users if str(u.get("mail", "")).casefold() == ref), None
        )
        if guest is None or guest.get("userType") != "Guest":
            raise GraphError(404, "Request_ResourceNotFound", "Guest not found.")
        expiry = (store.clock.date() + timedelta(days=GUEST_LIFETIME_DAYS)).isoformat()
        guest["expiryDate"] = expiry
        ledger.add(
            "guest_renewed",
            approval,
            guest=guest["upn"],
            sponsor=data.get("sponsor"),
            expiry=expiry,
        )
        return JSONResponse(content={"guest": guest["upn"], "expiryDate": expiry})

    @app.post("/mock/sharepoint/external-shares", response_model=None)
    async def external_share(request: Request) -> JSONResponse:
        approval = authorise(request)
        data = await _json(request)
        entry = ledger.add(
            "external_share_created",
            approval,
            site=_need(data, "site"),
            recipient=_need(data, "recipient"),
            permission=_need(data, "permission"),
            expires_in_days=data.get("expires_in_days"),
        )
        return JSONResponse(status_code=201, content={"id": f"SHARE-{entry['seq']:04d}"})

    @app.post("/mock/onedrive/access-grants", response_model=None)
    async def onedrive_grant(request: Request) -> JSONResponse:
        approval = authorise(request)
        data = await _json(request)
        entry = ledger.add(
            "onedrive_access_granted",
            approval,
            leaver=_need(data, "leaver"),
            manager=_need(data, "manager"),
        )
        return JSONResponse(status_code=201, content={"id": f"GRANT-{entry['seq']:04d}"})

    @app.post("/mock/hr/checklists", response_model=None)
    async def checklist(request: Request) -> JSONResponse:
        approval = authorise(request)
        data = await _json(request)
        entry = ledger.add(
            "checklist_started", approval, kind=_need(data, "kind"), user=_need(data, "user")
        )
        return JSONResponse(status_code=201, content={"id": f"CHK-{entry['seq']:04d}"})

    return app
