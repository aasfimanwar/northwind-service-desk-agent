"""HTTP layer of the demo web UI (ADR-0039): two pages and a small JSON API on localhost."""

from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from northwind_agent.desk.executor import ExecutionError
from northwind_agent.desk.workflow import WorkflowError
from northwind_agent.web.auth import AuthError, OidcAuth
from northwind_agent.web.service import DeskService

Json = dict[str, Any]
STATIC = Path(__file__).parent / "static"
# the React build (frontend/); the plain pages are served when it has not been built
DIST = Path(__file__).parent / "dist"
DIST_TYPES = {".js": "text/javascript", ".css": "text/css"}
ASSETS = {"app.css": "text/css", "chat.js": "text/javascript", "approver.js": "text/javascript"}
PAGE_FILES = ("chat.html", "approver.html")
ALLOWED_HOSTS = frozenset({"127.0.0.1", "localhost", "testserver"})
NOTICE = (
    "Demo with synthetic data. There is no sign-in: the approver address you type stands in for "
    "a signed-in approver. Who may approve is still decided by the approval workflow."
)
SIGNED_NOTICE = "Demo with synthetic data. Your identity comes from your sign-in."
SESSION, STATE = "session", "login_state"
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
}


class TicketIn(BaseModel):
    # ignored when sign-in is on: the session names the requester
    requester: str = Field(default="", max_length=200)
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=4000)


class DecisionIn(BaseModel):
    approver: str = Field(default="", max_length=200)
    comment: str = Field(default="", max_length=500)


def create_app(
    service: DeskService,
    info: Mapping[str, str],
    allowed_hosts: frozenset[str] = ALLOWED_HOSTS,
    dist: Path = DIST,
    auth: OidcAuth | None = None,
) -> FastAPI:
    texts = {name: (STATIC / name).read_text(encoding="utf-8") for name in (*ASSETS, *PAGE_FILES)}
    built: dict[str, str] = {}
    if (dist / "index.html").is_file():
        built = {p.name: p.read_text(encoding="utf-8") for p in dist.iterdir() if p.is_file()}
    app = FastAPI(
        title="Northwind service desk (demo)", docs_url=None, redoc_url=None, openapi_url=None
    )

    @app.middleware("http")
    async def guard(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        host = request.headers.get("host", "").rsplit(":", 1)[0]
        response: Response
        if host not in allowed_hosts:
            response = JSONResponse(status_code=400, content={"detail": "Unexpected host."})
        elif request.method == "POST" and request.headers.get("origin") not in (
            None,
            f"{request.url.scheme}://{request.headers.get('host')}",
        ):
            response = JSONResponse(status_code=403, content={"detail": "Unexpected origin."})
        elif (
            auth is not None
            and request.url.path.startswith("/api/")
            and request.url.path not in ("/api/info", "/api/me")
            and auth.user(request.cookies.get(SESSION, "")) is None
        ):
            response = JSONResponse(status_code=401, content={"detail": "Sign in first."})
        else:
            response = await call_next(request)
        for key, value in SECURITY_HEADERS.items():
            response.headers[key] = value
        return response

    @app.exception_handler(WorkflowError)
    async def workflow_error(_request: Request, exc: WorkflowError) -> JSONResponse:
        status = 404 if exc.code == "unknown_request" else 409
        detail = {"code": exc.code, "message": exc.message}
        return JSONResponse(status_code=status, content={"detail": detail})

    @app.exception_handler(ExecutionError)
    async def execution_error(_request: Request, exc: ExecutionError) -> JSONResponse:
        detail = {"code": "execution_failed", "message": str(exc)}
        return JSONResponse(status_code=409, content={"detail": detail})

    @app.get("/", response_class=HTMLResponse)
    def chat_page() -> str:
        return built.get("index.html", texts["chat.html"])

    @app.get("/approver", response_class=HTMLResponse)
    def approver_page() -> str:
        return built.get("index.html", texts["approver.html"])

    @app.get("/ui/{name}")
    def ui_asset(name: str) -> Response:
        media_type = DIST_TYPES.get(Path(name).suffix)
        if media_type is None or name not in built:
            raise HTTPException(status_code=404, detail="Not found.")
        return Response(content=built[name], media_type=media_type)

    @app.get("/assets/{name}")
    def asset(name: str) -> Response:
        media_type = ASSETS.get(name)
        if media_type is None:
            raise HTTPException(status_code=404, detail="Not found.")
        return Response(content=texts[name], media_type=media_type)

    @app.get("/api/info")
    def get_info() -> Json:
        return {**info, "notice": NOTICE if auth is None else SIGNED_NOTICE}

    def signed_in(request: Request) -> str | None:
        return None if auth is None else auth.user(request.cookies.get(SESSION, ""))

    @app.get("/api/me")
    def me(request: Request) -> Json:
        return {"auth": auth is not None, "user": signed_in(request)}

    if auth is not None:

        @app.get("/auth/login")
        def login() -> RedirectResponse:
            url, state = auth.start()
            response = RedirectResponse(url, status_code=302)
            response.set_cookie(STATE, state, max_age=600, httponly=True, samesite="lax")
            return response

        @app.get("/auth/callback")
        def callback(request: Request, code: str = "", state: str = "") -> Response:
            try:
                session = auth.finish(code, state, request.cookies.get(STATE, ""))
            except AuthError as exc:
                return JSONResponse(status_code=401, content={"detail": str(exc)})
            response = RedirectResponse("/", status_code=302)
            response.delete_cookie(STATE)
            response.set_cookie(SESSION, session, httponly=True, samesite="lax")
            return response

        @app.post("/auth/logout")
        def logout(request: Request) -> Response:
            auth.end(request.cookies.get(SESSION, ""))
            response = JSONResponse({"ok": True})
            response.delete_cookie(SESSION)
            return response

    @app.post("/api/tickets", status_code=202)
    def create_ticket(payload: TicketIn, request: Request) -> Json:
        requester = signed_in(request) or payload.requester
        try:
            return service.submit_ticket(requester, payload.subject, payload.body)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    @app.get("/api/tickets/{job_id}")
    def get_ticket(job_id: str, request: Request) -> Json:
        job = service.get_ticket(job_id)
        user = signed_in(request)
        if job is None or (user is not None and job["requester"] != user):
            raise HTTPException(status_code=404, detail="There is no such ticket.")
        return job

    @app.get("/api/approvals")
    def list_approvals(request: Request) -> list[Json]:
        user = signed_in(request)
        rows = service.list_requests()
        if user is None:
            return rows
        return [{**r, **service.actions(user, r)} for r in rows if service.may_see(user, r)]

    @app.get("/api/changes")
    def list_changes(request: Request) -> list[Json]:
        user = signed_in(request)
        if user is None:
            return service.changes()
        seen = {r["request_id"] for r in service.list_requests() if service.may_see(user, r)}
        return [c for c in service.changes() if c.get("approval_request") in seen]

    def decide(request: Request, request_id: str, payload: DecisionIn, decision: str) -> Json:
        approver = signed_in(request) or payload.approver
        try:
            return service.decide(request_id, approver, decision, payload.comment)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    @app.post("/api/approvals/{request_id}/approve")
    def approve(request_id: str, payload: DecisionIn, request: Request) -> Json:
        return decide(request, request_id, payload, "approve")

    @app.post("/api/approvals/{request_id}/reject")
    def reject(request_id: str, payload: DecisionIn, request: Request) -> Json:
        return decide(request, request_id, payload, "reject")

    @app.post("/api/approvals/{request_id}/execute")
    def execute(request_id: str, request: Request) -> Json:
        user = signed_in(request)
        if user is not None and not service.may_execute(user, request_id):
            raise HTTPException(status_code=403, detail="Only an approver or IT can run this.")
        return service.execute(request_id)

    return app
