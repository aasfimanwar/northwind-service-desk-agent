"""Executes approved requests against the mock tenant (ADR-0025).

The executor is the only holder of the write client. It runs a request only when the workflow
hands it over as approved, and the mock's write app independently refuses writes for any request
that the workflow does not report as executing. The agent-facing code never imports this module.
"""

from collections.abc import Callable
from typing import Any

from northwind_agent.desk.approvals import ApprovalRequest
from northwind_agent.desk.audit import AuditLog
from northwind_agent.desk.graph_client import GraphGet
from northwind_agent.desk.graph_writer import GraphWriter
from northwind_agent.desk.workflow import ApprovalWorkflow

Json = dict[str, Any]


class ExecutionError(Exception):
    """The tenant refused or could not apply an approved request."""


class Executor:
    def __init__(
        self,
        *,
        workflow: ApprovalWorkflow,
        reader: GraphGet,
        writer: GraphWriter,
        audit: AuditLog,
    ) -> None:
        self._workflow = workflow
        self._reader = reader
        self._writer = writer
        self._audit = audit

    def execute(self, request_id: str) -> Json:
        request = self._workflow.claim(request_id)
        handlers: dict[str, Callable[[ApprovalRequest], Json]] = {
            "request_group_add": self._group_add,
            "request_guest_invite": self._guest_invite,
            "request_guest_renewal": self._guest_renewal,
            "request_external_share": self._external_share,
            "request_leaver_onedrive_access": self._onedrive,
            "start_onboarding_checklist": self._checklist,
            "start_offboarding_checklist": self._checklist,
        }
        try:
            handler = handlers.get(request.action)
            if handler is None:
                raise ExecutionError(f"no executor for action {request.action}")
            result = handler(request)
        except ExecutionError as exc:
            self._workflow.release(request_id, str(exc))
            raise
        self._workflow.complete(request_id)
        self._audit.append(
            "executed", {"request_id": request_id, "action": request.action, "result": result}
        )
        return result

    # ---- helpers -----------------------------------------------------------------------------
    def _post(self, request: ApprovalRequest, path: str, body: Json) -> Json:
        status, payload = self._writer.post(path, body, approval_request_id=request.request_id)
        if status >= 400:
            message = payload.get("error", {}).get("message", "")
            raise ExecutionError(f"{status} {message}".strip())
        return payload

    def _lookup_id(self, path: str, prop: str, value: str) -> str:
        safe = value.replace("'", "''")
        status, body = self._reader.get(path, {"$filter": f"{prop} eq '{safe}'", "$top": "2"})
        if status != 200 or not body.get("value"):
            raise ExecutionError(f"{value} was not found")
        return str(body["value"][0]["id"])

    # ---- one handler per action --------------------------------------------------------------
    def _group_add(self, request: ApprovalRequest) -> Json:
        args = request.arguments
        group_id = self._lookup_id("/v1.0/groups", "displayName", str(args["group"]))
        user_id = self._lookup_id("/v1.0/users", "userPrincipalName", str(args["user"]))
        self._post(
            request,
            f"/v1.0/groups/{group_id}/members/$ref",
            {
                "@odata.id": f"https://graph.microsoft.com/v1.0/directoryObjects/{user_id}",
                "x_mock": {"end_date": args.get("end_date")},
            },
        )
        return {"group": args["group"], "user": args["user"], "end_date": args.get("end_date")}

    def _guest_invite(self, request: ApprovalRequest) -> Json:
        args = request.arguments
        payload = self._post(
            request,
            "/v1.0/invitations",
            {
                "invitedUserEmailAddress": args["email"],
                "x_mock": {
                    "site": args.get("site"),
                    "sponsor": args.get("sponsor"),
                    "nda": args.get("nda"),
                },
            },
        )
        return {"invited": args["email"], "status": payload.get("status")}

    def _guest_renewal(self, request: ApprovalRequest) -> Json:
        args = request.arguments
        payload = self._post(
            request,
            "/mock/entra/guests/renew",
            {"guest": args["guest"], "sponsor": args.get("sponsor")},
        )
        return {"guest": payload.get("guest"), "expiryDate": payload.get("expiryDate")}

    def _external_share(self, request: ApprovalRequest) -> Json:
        args = request.arguments
        payload = self._post(
            request,
            "/mock/sharepoint/external-shares",
            {
                "site": args["site"],
                "recipient": args["recipient"],
                "permission": args["permission"],
                "expires_in_days": args.get("expires_in_days"),
            },
        )
        return {"share": payload.get("id")}

    def _onedrive(self, request: ApprovalRequest) -> Json:
        args = request.arguments
        payload = self._post(
            request,
            "/mock/onedrive/access-grants",
            {"leaver": args["leaver"], "manager": args["manager"]},
        )
        return {"grant": payload.get("id")}

    def _checklist(self, request: ApprovalRequest) -> Json:
        kind = "onboarding" if request.action == "start_onboarding_checklist" else "offboarding"
        payload = self._post(
            request, "/mock/hr/checklists", {"kind": kind, "user": request.arguments["user"]}
        )
        return {"checklist": payload.get("id"), "kind": kind}
