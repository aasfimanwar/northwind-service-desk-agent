"""Read-only mock of the Microsoft Graph endpoints the service desk agent needs.

/v1.0/... routes are Graph-shaped. /mock/... routes are NOT Graph: the HR record, the
ticket lookup and the clock are stand-ins and are documented as mocks in the platform mapping.
Writes are deliberately absent in Phase 1b; Phase 3 adds approval-gated writes.
"""

from collections.abc import Callable
from typing import Annotated

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from northwind_agent.mock_graph.filters import FilterError, matches, parse_filter
from northwind_agent.mock_graph.shapes import (
    device_shape,
    group_shape,
    iso,
    signin_shape,
    site_shape,
    user_shape,
)
from northwind_agent.mock_graph.store import Json, Store

DEFAULT_TOP = 100
MAX_TOP = 999

FilterParam = Annotated[str | None, Query(alias="$filter")]
TopParam = Annotated[int, Query(alias="$top", ge=1, le=MAX_TOP)]
SkipParam = Annotated[str | None, Query(alias="$skiptoken")]
SearchParam = Annotated[str | None, Query(alias="search")]

USER_FIELDS = {
    "mail": "mail",
    "userPrincipalName": "upn",
    "displayName": "displayName",
    "department": "department",
    "country": "country",
    "officeLocation": "officeLocation",
    "jobTitle": "jobTitle",
    "employeeId": "employeeId",
}
GROUP_FIELDS = {"displayName": "displayName", "classification": "classification"}
DEVICE_FIELDS = {
    "userPrincipalName": "ownerUpn",
    "deviceName": "deviceName",
    "complianceState": "complianceState",
    "operatingSystem": "platform",
}
SIGNIN_FIELDS = {"userPrincipalName": "userUpn", "appDisplayName": "app"}


class GraphError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _error_response(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


def _not_found(key: str) -> GraphError:
    return GraphError(
        404,
        "Request_ResourceNotFound",
        f"Resource '{key}' does not exist or one of its queried reference-property "
        "objects are not present.",
    )


def _select(records: list[Json], filter_expr: str | None, field_map: dict[str, str]) -> list[Json]:
    if not filter_expr:
        return records
    try:
        clauses = parse_filter(filter_expr, frozenset(field_map))
    except FilterError as exc:
        raise GraphError(400, "Request_UnsupportedQuery", str(exc)) from None
    return [r for r in records if matches(r, clauses, field_map)]


def _contains(records: list[Json], needle: str | None, fields: tuple[str, ...]) -> list[Json]:
    if not needle:
        return records
    wanted = needle.casefold()
    return [r for r in records if any(wanted in str(r.get(f) or "").casefold() for f in fields)]


def _page(
    request: Request,
    collection: str,
    records: list[Json],
    shape: Callable[[Json], Json],
    top: int,
    skip: str | None,
) -> Json:
    try:
        start = int(skip) if skip else 0
    except ValueError:
        raise GraphError(400, "Request_BadRequest", "Invalid $skiptoken.") from None
    if start < 0:
        raise GraphError(400, "Request_BadRequest", "Invalid $skiptoken.")
    end = start + top
    base = str(request.base_url).rstrip("/")
    body: Json = {
        "@odata.context": f"{base}/v1.0/$metadata#{collection}",
        "value": [shape(r) for r in records[start:end]],
    }
    if end < len(records):
        body["@odata.nextLink"] = str(request.url.include_query_params(**{"$skiptoken": str(end)}))
    return body


def _user(store: Store, key: str) -> Json:
    found = store.users_by_id.get(key) or store.users_by_upn.get(key.casefold())
    if found is None:
        raise _not_found(key)
    return found


def _group(store: Store, key: str) -> Json:
    found = store.groups_by_id.get(key)
    if found is None:
        raise _not_found(key)
    return found


def create_app(store: Store) -> FastAPI:
    app = FastAPI(
        title="Northwind mock Microsoft Graph", docs_url=None, redoc_url=None, openapi_url=None
    )

    @app.exception_handler(GraphError)
    async def graph_error_handler(_request: Request, exc: GraphError) -> JSONResponse:
        return _error_response(exc.status, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def validation_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        detail = "; ".join(
            f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()
        )
        return _error_response(400, "Request_BadRequest", detail)

    # ---- Graph-shaped, read-only ------------------------------------------------------
    @app.get("/v1.0/users", response_model=None)
    def list_users(
        request: Request,
        filter_expr: FilterParam = None,
        top: TopParam = DEFAULT_TOP,
        skip: SkipParam = None,
        search: SearchParam = None,
    ) -> Json:
        records = _select(store.users, filter_expr, USER_FIELDS)
        records = _contains(records, search, ("displayName", "upn"))
        return _page(request, "users", records, user_shape, top, skip)

    @app.get("/v1.0/users/{user_id}", response_model=None)
    def get_user(user_id: str) -> Json:
        return user_shape(_user(store, user_id))

    @app.get("/v1.0/users/{user_id}/manager", response_model=None)
    def get_manager(user_id: str) -> Json:
        user = _user(store, user_id)
        manager_upn = user.get("managerUpn")
        if not manager_upn:
            raise _not_found("manager")
        return user_shape(_user(store, manager_upn))

    @app.get("/v1.0/groups", response_model=None)
    def list_groups(
        request: Request,
        filter_expr: FilterParam = None,
        top: TopParam = DEFAULT_TOP,
        skip: SkipParam = None,
        search: SearchParam = None,
    ) -> Json:
        records = _select(store.groups, filter_expr, GROUP_FIELDS)
        records = _contains(records, search, ("displayName",))
        return _page(request, "groups", records, group_shape, top, skip)

    @app.get("/v1.0/groups/{group_id}", response_model=None)
    def get_group(group_id: str) -> Json:
        return group_shape(_group(store, group_id))

    @app.get("/v1.0/groups/{group_id}/owners", response_model=None)
    def get_group_owners(
        group_id: str, request: Request, top: TopParam = DEFAULT_TOP, skip: SkipParam = None
    ) -> Json:
        owners = store.owner_users(_group(store, group_id))
        return _page(request, "directoryObjects", owners, user_shape, top, skip)

    @app.get("/v1.0/groups/{group_id}/members", response_model=None)
    def get_group_members(
        group_id: str, request: Request, top: TopParam = DEFAULT_TOP, skip: SkipParam = None
    ) -> Json:
        members = store.member_users(_group(store, group_id))
        return _page(request, "directoryObjects", members, user_shape, top, skip)

    @app.get("/v1.0/sites", response_model=None)
    def list_sites(
        request: Request,
        search: SearchParam = None,
        top: TopParam = DEFAULT_TOP,
        skip: SkipParam = None,
    ) -> Json:
        records = store.sites
        if search:
            needle = search.casefold()
            records = [
                s
                for s in records
                if needle in str(s.get("name", "")).casefold()
                or needle in str(s.get("description") or "").casefold()
            ]
        records = sorted(records, key=lambda s: str(s["name"]).casefold())
        return _page(request, "sites", records, lambda s: site_shape(s, store.domain), top, skip)

    @app.get("/v1.0/sites/{site_id}", response_model=None)
    def get_site(site_id: str) -> Json:
        site = store.sites_by_id.get(site_id)
        if site is None:
            raise _not_found(site_id)
        return site_shape(site, store.domain)

    @app.get("/v1.0/deviceManagement/managedDevices", response_model=None)
    def list_devices(
        request: Request,
        filter_expr: FilterParam = None,
        top: TopParam = DEFAULT_TOP,
        skip: SkipParam = None,
    ) -> Json:
        records = _select(store.devices, filter_expr, DEVICE_FIELDS)
        return _page(
            request,
            "deviceManagement/managedDevices",
            records,
            lambda d: device_shape(d, store.clock),
            top,
            skip,
        )

    @app.get("/v1.0/auditLogs/signIns", response_model=None)
    def list_signins(
        request: Request,
        filter_expr: FilterParam = None,
        top: TopParam = DEFAULT_TOP,
        skip: SkipParam = None,
    ) -> Json:
        records = _select(store.signins, filter_expr, SIGNIN_FIELDS)
        return _page(request, "auditLogs/signIns", records, signin_shape, top, skip)

    # ---- NOT Graph: mocks of other systems --------------------------------------------
    @app.get("/mock/hr/records/{upn}", response_model=None)
    def get_hr_record(upn: str) -> Json:
        record = store.hr.get(upn.casefold())
        if record is None:
            raise _not_found(upn)
        return record

    @app.get("/mock/itsm/tickets/{ticket_id}", response_model=None)
    def get_ticket(ticket_id: str) -> Json:
        ticket = store.tickets.get(ticket_id)
        if ticket is None:
            raise _not_found(ticket_id)
        return ticket

    @app.get("/mock/clock", response_model=None)
    def get_clock() -> Json:
        return {"now": iso(store.clock)}

    return app
