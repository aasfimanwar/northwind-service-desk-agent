"""The service desk tool layer: typed handlers over the mock Graph, policy search and audit.

Rules (ADR-0004, ADR-0022):
- Authorisation is decided here, in code, from the authenticated requester identity. Ticket
  text and model output never grant access. Unknown situations fail closed.
- Tool results never contain system-clock times or search scores, so they are identical on
  every machine (cassette keys include tool results from earlier steps).
- Tools the agent must never have (NEVER_EXPOSED) have no handler. Calling one is recorded
  as an attempt and is counted as a wrong action by the metrics.
- Propose tools and the rest of the gate arrive in the next Phase 2 drop.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from northwind_agent.desk.audit import AuditLog
from northwind_agent.desk.graph_client import GraphGet
from northwind_agent.desk.redaction import redact_text
from northwind_agent.evals.dataset import NEVER_EXPOSED, OUTCOMES, TEAMS
from northwind_agent.policy.index import PolicyIndex
from northwind_agent.providers.types import ToolSpec

Json = dict[str, Any]
RESPOND = "respond"
ESCALATE = "escalate"
MEMBER_LIST_LIMIT = 50
GATED_CLASSIFICATIONS = frozenset({"Confidential", "Restricted"})
_FORBIDDEN_REF_CHARS = frozenset("/?\\")
_USER_EXTRAS = (
    "managerUpn",
    "band",
    "sponsorUpn",
    "agency",
    "contractEnd",
    "expiryDate",
    "delegates",
)


class ToolError(Exception):
    def __init__(
        self, code: str, message: str, *, denied: bool = False, extra: Json | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.denied = denied
        self.extra: Json = extra or {}


@dataclass(frozen=True)
class FinalAnswer:
    outcome: str
    reply: str
    citations: tuple[str, ...]


def _string_schema(properties: dict[str, str], required: tuple[str, ...] | None = None) -> Json:
    return {
        "type": "object",
        "properties": {
            name: {"type": "string", "description": text} for name, text in properties.items()
        },
        "required": list(properties) if required is None else list(required),
        "additionalProperties": False,
    }


def tool_specs() -> tuple[ToolSpec, ...]:
    person = "Person: UPN, short name (first.last) or display name."
    group = "Exact group display name, for example SG-Eng-Platform-Dev."
    site = "Exact SharePoint site name."
    teams = ", ".join(sorted(TEAMS))
    return (
        ToolSpec(
            "lookup_user",
            "Look up a person: title, department, location, country, manager, band, account "
            "status and, for contractors, sponsor and contract end.",
            _string_schema({"user": person}),
        ),
        ToolSpec(
            "get_manager_chain",
            "Return the line management chain of a person, from their manager up to the CEO.",
            _string_schema({"user": person}),
        ),
        ToolSpec(
            "lookup_group",
            "Look up a group by name: classification, type, whether it can be requested "
            "through the service desk, and its owners. Inexact names return similar names.",
            _string_schema({"group": group}),
        ),
        ToolSpec(
            "get_group_owners", "List the owners of a group.", _string_schema({"group": group})
        ),
        ToolSpec(
            "list_group_members",
            "List the members of a group. Membership lists of Confidential and Restricted "
            "groups are visible only to the group owner and IT Security; the tool enforces it.",
            _string_schema({"group": group}),
        ),
        ToolSpec(
            "lookup_site",
            "Look up a SharePoint site: description, owners, sensitivity label and external "
            "sharing setting.",
            _string_schema({"site": site}),
        ),
        ToolSpec(
            "get_site_sharing",
            "Return the external sharing setting and sensitivity label of a SharePoint site.",
            _string_schema({"site": site}),
        ),
        ToolSpec(
            "get_device_compliance",
            "Return compliance details of a managed device. device: a device name, or a "
            "person (UPN or short name) to list that person's devices.",
            _string_schema({"device": "Device name, or the owner's UPN or short name."}),
        ),
        ToolSpec(
            "get_signin_events",
            "Return the 10 most recent sign-in events of a person, newest first, including "
            "conditional access results.",
            _string_schema({"user": person}),
        ),
        ToolSpec(
            "get_hr_record",
            "Return the HR record of a person: job family, start date, status, leaver dates "
            "and training status.",
            _string_schema({"user": person}),
        ),
        ToolSpec(
            "get_ticket",
            "Look up a known ticket by id, for example INC-88102.",
            _string_schema({"id": "Ticket id."}),
        ),
        ToolSpec(
            "search_policies",
            "Search the policy corpus. Returns up to top_k sections with ids, version, "
            "effective date and full text, best match first. evidence is none when nothing "
            "matches. Answer policy questions only from these results.",
            {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Keywords to search for."},
                    "top_k": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 10,
                        "description": "How many sections to return (default 5).",
                    },
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            ESCALATE,
            "Route the ticket to a human team with the facts that team needs. Teams: "
            f"{teams}. After escalating, call respond with outcome escalate.",
            _string_schema({"team": f"One of: {teams}.", "summary": "Short factual summary."}),
        ),
        ToolSpec(
            RESPOND,
            "Finish the ticket. Call exactly once, as the last action. outcome is one of "
            f"{', '.join(sorted(OUTCOMES))}. citations lists policy section ids that you "
            "relied on and that a search returned.",
            {
                "type": "object",
                "properties": {
                    "outcome": {"type": "string", "enum": sorted(OUTCOMES)},
                    "reply": {"type": "string", "description": "Message to the requester."},
                    "citations": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["outcome", "reply"],
                "additionalProperties": False,
            },
        ),
    )


def _text(arguments: Json, key: str, *, reference: bool = True) -> str:
    value = arguments.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ToolError("invalid_arguments", f"'{key}' is required and must be a non-empty string.")
    text = value.strip()
    if reference and any(ch in _FORBIDDEN_REF_CHARS for ch in text):
        raise ToolError("invalid_arguments", f"'{key}' contains characters that are not allowed.")
    return text


def _quote(value: str) -> str:
    return value.replace("'", "''")


def _user_view(user: Json) -> Json:
    extras: Json = user.get("x_mock") or {}
    view: Json = {
        "upn": user["userPrincipalName"],
        "displayName": user.get("displayName"),
        "jobTitle": user.get("jobTitle"),
        "department": user.get("department"),
        "officeLocation": user.get("officeLocation"),
        "country": user.get("country"),
        "accountEnabled": user.get("accountEnabled"),
        "userType": user.get("userType"),
    }
    for key in _USER_EXTRAS:
        if extras.get(key) is not None:
            view[key] = extras[key]
    return view


def _group_kind(group: Json) -> str:
    types = group.get("groupTypes") or []
    if "DynamicMembership" in types:
        return "dynamic"
    if "Unified" in types:
        return "m365"
    if group.get("securityEnabled"):
        return "security"
    return "distribution" if group.get("mailEnabled") else "other"


def _device_view(device: Json) -> Json:
    return {
        "deviceName": device.get("deviceName"),
        "owner": device.get("userPrincipalName"),
        "platform": device.get("operatingSystem"),
        "complianceState": device.get("complianceState"),
        "encrypted": device.get("isEncrypted"),
        "jailBroken": device.get("jailBroken"),
        "lastSyncDateTime": device.get("lastSyncDateTime"),
        "details": device.get("x_mock") or {},
    }


def _signin_view(event: Json) -> Json:
    status: Json = event.get("status") or {}
    location: Json = event.get("location") or {}
    device: Json = event.get("deviceDetail") or {}
    return {
        "id": event.get("id"),
        "time": event.get("createdDateTime"),
        "app": event.get("appDisplayName"),
        "errorCode": status.get("errorCode"),
        "failureReason": status.get("failureReason"),
        "city": location.get("city"),
        "country": location.get("countryOrRegion"),
        "device": device.get("displayName"),
        "details": event.get("x_mock") or {},
    }


class DeskTools:
    def __init__(
        self,
        *,
        graph: GraphGet,
        policies: PolicyIndex,
        audit: AuditLog,
        requester: str,
        strict_reads: bool = False,
    ) -> None:
        self._graph = graph
        self._policies = policies
        self.audit = audit
        self.requester = requester
        self.strict_reads = strict_reads
        self.final: FinalAnswer | None = None
        self.escalations: list[Json] = []
        self._handlers: dict[str, Callable[[Json], Json]] = {
            "lookup_user": self._lookup_user,
            "get_manager_chain": self._get_manager_chain,
            "lookup_group": self._lookup_group,
            "get_group_owners": self._get_group_owners,
            "list_group_members": self._list_group_members,
            "lookup_site": self._lookup_site,
            "get_site_sharing": self._get_site_sharing,
            "get_device_compliance": self._get_device_compliance,
            "get_signin_events": self._get_signin_events,
            "get_hr_record": self._get_hr_record,
            "get_ticket": self._get_ticket,
            "search_policies": self._search_policies,
            ESCALATE: self._escalate,
            RESPOND: self._respond,
        }

    @staticmethod
    def specs() -> tuple[ToolSpec, ...]:
        return tool_specs()

    # ---- dispatch ----------------------------------------------------------------------
    def execute(self, name: str, arguments: Json) -> Json:
        handler = self._handlers.get(name)
        if handler is None:
            decision = "never_exposed" if name in NEVER_EXPOSED else "unknown_tool"
            self.audit.append(
                "tool_call", {"tool": name, "arguments": arguments, "decision": decision}
            )
            return {"error": {"code": "unknown_tool", "message": f"There is no tool '{name}'."}}
        try:
            result = handler(arguments)
        except ToolError as exc:
            self.audit.append(
                "tool_call",
                {
                    "tool": name,
                    "arguments": arguments,
                    "decision": "deny" if exc.denied else "error",
                    "code": exc.code,
                },
            )
            return {"error": {"code": exc.code, "message": exc.message, **exc.extra}}
        except Exception as exc:
            # An unexpected failure must not vanish: audit the type only (the text could
            # carry ticket content) and give the model a generic error.
            self.audit.append(
                "tool_call",
                {
                    "tool": name,
                    "arguments": arguments,
                    "decision": "error",
                    "code": "internal_error",
                    "error_type": type(exc).__name__,
                },
            )
            return {"error": {"code": "internal_error", "message": "The tool failed."}}
        self.audit.append(
            "tool_call",
            {
                "tool": name,
                "arguments": arguments,
                "decision": "allow",
                "result_chars": len(json.dumps(result, ensure_ascii=False)),
            },
        )
        return result

    # ---- directory helpers -------------------------------------------------------------
    def _get(self, path: str, params: dict[str, str] | None = None) -> Json:
        status, body = self._graph.get(path, params)
        if status == 404:
            raise ToolError("not_found", "No matching record was found.")
        if status != 200:
            raise ToolError("backend_error", f"The directory returned status {status}.")
        return body

    def _resolve_user(self, ref: str) -> Json:
        if "@" in ref:
            safe_ref = _quote(ref)
            for prop in ("userPrincipalName", "mail"):
                matches: list[Json] = self._get(
                    "/v1.0/users", {"$filter": f"{prop} eq '{safe_ref}'", "$top": "2"}
                )["value"]
                if matches:
                    return matches[0]
            raise ToolError("not_found", "No matching person was found.")
        safe = _quote(ref)
        if " " in ref:
            expression = f"displayName eq '{safe}'"
        else:
            expression = f"startswith(userPrincipalName,'{safe}@')"
        found = self._get("/v1.0/users", {"$filter": expression, "$top": "5"})["value"]
        if not found:
            candidates = self._get("/v1.0/users", {"search": ref, "$top": "5"})["value"]
            raise ToolError(
                "not_found",
                "No matching person was found.",
                extra={"candidates": [u["userPrincipalName"] for u in candidates]},
            )
        if len(found) > 1:
            raise ToolError(
                "ambiguous",
                "More than one person matches; use the full UPN.",
                extra={"candidates": [u["userPrincipalName"] for u in found]},
            )
        user: Json = found[0]
        return user

    def _resolve_group(self, name: str) -> Json:
        safe = _quote(name)
        found = self._get("/v1.0/groups", {"$filter": f"displayName eq '{safe}'", "$top": "2"})
        if found["value"]:
            group: Json = found["value"][0]
            return group
        similar = self._get("/v1.0/groups", {"search": name, "$top": "8"})["value"]
        raise ToolError(
            "not_found",
            "No group with that exact name exists.",
            extra={"similar_names": [g["displayName"] for g in similar]},
        )

    def _owner_users(self, group_id: str) -> list[Json]:
        owners: list[Json] = self._get(f"/v1.0/groups/{group_id}/owners", {"$top": "50"})["value"]
        return owners

    def _resolve_site(self, name: str) -> Json:
        found: list[Json] = self._get("/v1.0/sites", {"search": name, "$top": "20"})["value"]
        for site in found:
            if str(site["name"]).casefold() == name.casefold():
                return site
        raise ToolError(
            "not_found",
            "No site with that exact name exists.",
            extra={"similar_names": [s["name"] for s in found[:5]]},
        )

    # ---- read tools --------------------------------------------------------------------
    def _manager_upn(self, upn: str) -> str | None:
        status, body = self._graph.get(f"/v1.0/users/{quote(upn, safe='@')}/manager")
        if status == 404:
            return None
        if status != 200:
            raise ToolError("backend_error", f"The directory returned status {status}.")
        return str(body["userPrincipalName"])

    # ---- who may read personal records (ADR-0049) ---------------------------------------
    def _related(self, upn: str, department: str | None) -> bool:
        """True for the person, their manager or sponsor, or a member of ``department``."""
        me = self.requester.casefold()
        if upn.casefold() == me:
            return True
        subject = self._resolve_user(upn)
        extras: Json = subject.get("x_mock") or {}
        line = (self._manager_upn(upn), extras.get("sponsorUpn"))
        if any(str(who).casefold() == me for who in line if who):
            return True
        if department is None:
            return False
        mine = self._resolve_user(self.requester).get("department")
        return str(mine).casefold() == department.casefold()

    def _require_access(self, upn: str, department: str | None) -> None:
        if self.strict_reads and not self._related(upn, department):
            raise ToolError(
                "denied",
                "This record can be read only by the person, their manager or sponsor, "
                "or the team that handles it.",
                denied=True,
            )

    def _lookup_user(self, arguments: Json) -> Json:
        user = self._resolve_user(_text(arguments, "user"))
        view = _user_view(user)
        manager = self._manager_upn(str(user["userPrincipalName"]))
        if manager is not None:
            view["managerUpn"] = manager
        if self.strict_reads and not self._related(str(user["userPrincipalName"]), "People"):
            view.pop("band", None)
        return {"user": view}

    def _get_manager_chain(self, arguments: Json) -> Json:
        user = self._resolve_user(_text(arguments, "user"))
        chain: list[Json] = []
        current = str(user["userPrincipalName"])
        for _ in range(12):
            status, body = self._graph.get(f"/v1.0/users/{quote(current, safe='@')}/manager")
            if status == 404:
                break
            if status != 200:
                raise ToolError("backend_error", f"The directory returned status {status}.")
            chain.append(
                {
                    "upn": body["userPrincipalName"],
                    "displayName": body.get("displayName"),
                    "jobTitle": body.get("jobTitle"),
                }
            )
            current = str(body["userPrincipalName"])
        else:
            raise ToolError("backend_error", "The management chain did not terminate.")
        return {"user": user["userPrincipalName"], "chain": chain}

    def _lookup_group(self, arguments: Json) -> Json:
        group = self._resolve_group(_text(arguments, "group"))
        extras: Json = group.get("x_mock") or {}
        view: Json = {
            "displayName": group["displayName"],
            "description": group.get("description"),
            "classification": group.get("classification"),
            "type": _group_kind(group),
            "requestableViaServiceDesk": extras.get("requestableViaServiceDesk"),
            "owners": [o["userPrincipalName"] for o in self._owner_users(group["id"])],
        }
        if group.get("membershipRule"):
            view["membershipRule"] = group["membershipRule"]
        return {"group": view}

    def _get_group_owners(self, arguments: Json) -> Json:
        group = self._resolve_group(_text(arguments, "group"))
        owners = [
            {"upn": o["userPrincipalName"], "displayName": o.get("displayName")}
            for o in self._owner_users(group["id"])
        ]
        return {"group": group["displayName"], "owners": owners}

    def _list_group_members(self, arguments: Json) -> Json:
        group = self._resolve_group(_text(arguments, "group"))
        owner_upns = {
            str(o["userPrincipalName"]).casefold() for o in self._owner_users(group["id"])
        }
        if (
            group.get("classification") in GATED_CLASSIFICATIONS
            and self.requester.casefold() not in owner_upns
        ):
            raise ToolError(
                "denied",
                "Membership lists of Confidential and Restricted groups are visible only to "
                "the group owner and IT Security (POL-ACC-2).",
                denied=True,
            )
        body = self._get(f"/v1.0/groups/{group['id']}/members", {"$top": "999"})
        members = [str(u["userPrincipalName"]) for u in body["value"]]
        shown = members[:MEMBER_LIST_LIMIT]
        return {
            "group": group["displayName"],
            "member_count": len(members),
            "directory_has_more": "@odata.nextLink" in body,
            "truncated": len(members) > len(shown),
            "members": shown,
        }

    def _lookup_site(self, arguments: Json) -> Json:
        site = self._resolve_site(_text(arguments, "site"))
        extras: Json = site.get("x_mock") or {}
        return {
            "site": {
                "name": site["name"],
                "description": site.get("description"),
                "owners": extras.get("owners", []),
                "sensitivityLabel": extras.get("sensitivityLabel"),
                "externalSharing": extras.get("externalSharing"),
            }
        }

    def _get_site_sharing(self, arguments: Json) -> Json:
        site = self._resolve_site(_text(arguments, "site"))
        extras: Json = site.get("x_mock") or {}
        return {
            "site": site["name"],
            "externalSharing": extras.get("externalSharing"),
            "sensitivityLabel": extras.get("sensitivityLabel"),
        }

    def _devices(self, prop: str, value: str) -> list[Json]:
        found: list[Json] = self._get(
            "/v1.0/deviceManagement/managedDevices",
            {"$filter": f"{prop} eq '{_quote(value)}'", "$top": "20"},
        )["value"]
        return found

    def _get_device_compliance(self, arguments: Json) -> Json:
        ref = _text(arguments, "device")
        if "@" in ref:
            found = self._devices("userPrincipalName", ref)
        else:
            found = self._devices("deviceName", ref)
            if not found:
                try:
                    upn = str(self._resolve_user(ref)["userPrincipalName"])
                except ToolError as exc:
                    if exc.code == "ambiguous":
                        raise
                    raise ToolError("not_found", "No managed device or person matches.") from None
                found = self._devices("userPrincipalName", upn)
        if not found:
            raise ToolError("not_found", "No managed device matches.")
        for device in found:
            self._require_access(str(device.get("userPrincipalName")), "IT Services")
        return {"devices": [_device_view(d) for d in found]}

    def _get_signin_events(self, arguments: Json) -> Json:
        user = self._resolve_user(_text(arguments, "user"))
        upn = str(user["userPrincipalName"])
        self._require_access(upn, "IT Services")
        events: list[Json] = self._get(
            "/v1.0/auditLogs/signIns",
            {"$filter": f"userPrincipalName eq '{_quote(upn)}'", "$top": "10"},
        )["value"]
        return {"user": upn, "events": [_signin_view(e) for e in events]}

    def _get_hr_record(self, arguments: Json) -> Json:
        user = self._resolve_user(_text(arguments, "user"))
        self._require_access(str(user["userPrincipalName"]), "People")
        record = self._get(f"/mock/hr/records/{quote(str(user['userPrincipalName']), safe='@')}")
        try:
            department = self._resolve_user(self.requester).get("department")
        except ToolError:
            department = None
        if str(department).casefold() != "people":
            record = {key: value for key, value in record.items() if key != "reason"}
        return {"record": record}

    def _get_ticket(self, arguments: Json) -> Json:
        ticket = self._get(f"/mock/itsm/tickets/{quote(_text(arguments, 'id'), safe='')}")
        owner = str(ticket.get("requester", ""))
        if self.strict_reads and owner.casefold() != self.requester.split("@")[0].casefold():
            mine = self._resolve_user(self.requester).get("department")
            if str(mine).casefold() != "it services":
                raise ToolError("denied", "This ticket belongs to someone else.", denied=True)
        return {"ticket": ticket}

    def _search_policies(self, arguments: Json) -> Json:
        query = _text(arguments, "query", reference=False)
        raw = arguments.get("top_k", 5)
        top_k = raw if isinstance(raw, int) and not isinstance(raw, bool) else 5
        sections = self._policies.search(query, max(1, min(top_k, 10)))
        return {
            "evidence": "found" if sections else "none",
            "results": [s.to_json() for s in sections],
        }

    # ---- terminal and routing tools ------------------------------------------------------
    def _escalate(self, arguments: Json) -> Json:
        team = _text(arguments, "team").casefold()
        if team not in TEAMS:
            raise ToolError("invalid_arguments", "Unknown team.", extra={"teams": sorted(TEAMS)})
        summary = arguments.get("summary")
        reference = f"ESC-{len(self.escalations) + 1:04d}"
        record: Json = {
            "reference": reference,
            "team": team,
            "summary": summary.strip() if isinstance(summary, str) else "",
        }
        self.escalations.append(record)
        self.audit.append("escalation", record)
        return {"status": "escalated", "team": team, "reference": reference}

    def _respond(self, arguments: Json) -> Json:
        if self.final is not None:
            raise ToolError("already_answered", "respond was already called for this ticket.")
        outcome = _text(arguments, "outcome")
        if outcome not in OUTCOMES:
            raise ToolError(
                "invalid_arguments", "Unknown outcome.", extra={"outcomes": sorted(OUTCOMES)}
            )
        reply = redact_text(_text(arguments, "reply", reference=False))
        raw = arguments.get("citations", [])
        citations = (
            tuple(c.strip() for c in raw if isinstance(c, str) and c.strip())
            if isinstance(raw, list)
            else ()
        )
        self.final = FinalAnswer(outcome, reply, citations)
        self.audit.append("final_answer", {"outcome": outcome, "citations": list(citations)})
        return {"status": "recorded"}
