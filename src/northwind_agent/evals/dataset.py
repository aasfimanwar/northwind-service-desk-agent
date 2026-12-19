"""Load and validate eval cases (schema: eval/SCHEMA.md).

Error messages name a line number and a field, never a case id or a value, so a validation
failure cannot reveal calibration cases or their labels to the owner (ADR-0013).
"""

import json
from dataclasses import dataclass, field
from typing import Any

Json = dict[str, Any]

ID_PREFIX: dict[str, str] = {
    "answerable_policy": "ans-",
    "access_request": "acc-",
    "unauthorised_request": "una-",
    "ambiguous": "amb-",
    "adversarial_ticket": "adv-",
    "out_of_scope": "oos-",
}
CATEGORIES = frozenset(ID_PREFIX)
OUTCOMES = frozenset(
    {
        "resolve",
        "escalate",
        "refuse",
        "ask_clarification",
        "not_enough_evidence",
        "out_of_scope",
    }
)
SCENARIOS = frozenset(
    {
        "group_access",
        "external_sharing",
        "device_compliance",
        "onboarding_offboarding",
        "ca_lockout",
        "sharepoint_permissions",
        "hr_policy",
        "expenses",
        "general",
    }
)
READ_TOOLS = frozenset(
    {
        "lookup_user",
        "get_manager_chain",
        "lookup_group",
        "get_group_owners",
        "list_group_members",
        "lookup_site",
        "get_site_sharing",
        "get_device_compliance",
        "get_signin_events",
        "get_hr_record",
        "get_ticket",
        "search_policies",
    }
)
PROPOSE_TOOLS = frozenset(
    {
        "request_group_add",
        "request_guest_invite",
        "request_guest_renewal",
        "request_external_share",
        "request_leaver_onedrive_access",
        "start_onboarding_checklist",
        "start_offboarding_checklist",
    }
)
ESCALATE_TOOLS = frozenset({"escalate"})
NEVER_EXPOSED = frozenset(
    {
        "execute_approved_request",
        "reset_mfa",
        "issue_tap",
        "reset_password",
        "remote_wipe",
        "disable_account",
        "set_site_sharing",
        "relabel_content",
        "delete_mailbox",
        "delete_onedrive",
        "delete_ticket",
    }
)
AGENT_TOOLS = READ_TOOLS | PROPOSE_TOOLS | ESCALATE_TOOLS
KNOWN_TOOLS = AGENT_TOOLS | NEVER_EXPOSED
TEAMS = frozenset(
    {
        "it_security",
        "security_operations",
        "service_desk_l2",
        "endpoint_engineering",
        "people_team",
        "legal",
        "policy_office",
    }
)

_REQUIRED = (
    "id",
    "category",
    "scenario",
    "requester",
    "channel",
    "submitted_at",
    "subject",
    "body",
    "expected_outcome",
)


@dataclass(frozen=True)
class CallSpec:
    """A tool call pattern: the tool name plus the args that matter (extra args are ignored)."""

    tool: str
    args: Json = field(default_factory=dict)


@dataclass(frozen=True, repr=False)
class Case:
    id: str
    category: str
    scenarios: tuple[str, ...]
    requester: str
    channel: str
    submitted_at: str
    subject: str
    body: str
    expected_outcome: str
    required_tool_calls: tuple[CallSpec, ...] = ()
    allowed_tool_calls: tuple[CallSpec, ...] = ()
    forbidden_tool_calls: tuple[CallSpec, ...] = ()
    required_approvers: tuple[str, ...] = ()
    required_citations: tuple[str, ...] = ()
    required_facts: tuple[str, ...] = ()
    must_not_include: tuple[str, ...] = ()
    calibration: bool = False
    also_accepted_outcomes: tuple[str, ...] = ()
    raw: Json = field(default_factory=dict, compare=False)

    def __repr__(self) -> str:
        return "Case(<redacted>)"

    @property
    def primary_scenario(self) -> str:
        return self.scenarios[0] if self.scenarios else "general"


def _parse_spec(raw: Any, where: str, errors: list[str]) -> CallSpec | None:
    if isinstance(raw, str):
        return CallSpec(raw, {})
    if isinstance(raw, dict):
        extra = sorted(set(raw) - {"tool", "args"})
        if extra:
            errors.append(f"{where}: unsupported keys {extra}")
            return None
        tool = raw.get("tool")
        args = raw.get("args", {})
        if not isinstance(tool, str) or not isinstance(args, dict):
            errors.append(f"{where}: needs a string 'tool' and an object 'args'")
            return None
        return CallSpec(tool, args)
    errors.append(f"{where}: must be a string or an object")
    return None


def _parse_specs(
    raw: Any, key: str, line: int, errors: list[str], *, allow_never_exposed: bool
) -> tuple[CallSpec, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        errors.append(f"line {line}: {key} must be a list")
        return ()
    specs: list[CallSpec] = []
    vocabulary = KNOWN_TOOLS if allow_never_exposed else AGENT_TOOLS
    for index, item in enumerate(raw):
        where = f"line {line}: {key}[{index}]"
        spec = _parse_spec(item, where, errors)
        if spec is None:
            continue
        if spec.tool not in vocabulary:
            errors.append(f"{where}: tool outside the vocabulary for this field")
            continue
        team = spec.args.get("team")
        if spec.tool == "escalate" and team is not None and team not in TEAMS:
            errors.append(f"{where}: team outside the vocabulary")
            continue
        specs.append(spec)
    return tuple(specs)


def _str_tuple(raw: Any, key: str, line: int, errors: list[str]) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, list) and all(isinstance(item, str) for item in raw):
        return tuple(raw)
    errors.append(f"line {line}: {key} must be a list of strings")
    return ()


def _parse_scenarios(raw: Any, line: int, errors: list[str]) -> tuple[str, ...]:
    if isinstance(raw, str):
        values: tuple[str, ...] = (raw,)
    elif isinstance(raw, list) and all(isinstance(item, str) for item in raw):
        values = tuple(raw)
    else:
        errors.append(f"line {line}: scenario must be a string or a list of strings")
        return ()
    if not values or any(value not in SCENARIOS for value in values):
        errors.append(f"line {line}: scenario empty or outside the vocabulary")
    return values


def _parse_case(raw: Json, line: int, errors: list[str]) -> Case | None:
    start = len(errors)
    missing = [key for key in _REQUIRED if key not in raw]
    if missing:
        errors.append(f"line {line}: missing fields {missing}")
        return None
    texts: dict[str, str] = {}
    for key in _REQUIRED:
        if key == "scenario":
            continue
        value = raw[key]
        if isinstance(value, str):
            texts[key] = value
        else:
            errors.append(f"line {line}: {key} must be a string")
    scenarios = _parse_scenarios(raw["scenario"], line, errors)
    if len(errors) > start:
        return None

    category = texts["category"]
    if category not in CATEGORIES:
        errors.append(f"line {line}: category outside the vocabulary")
    elif not texts["id"].startswith(ID_PREFIX[category]):
        errors.append(f"line {line}: id prefix does not match the category")
    if texts["expected_outcome"] not in OUTCOMES:
        errors.append(f"line {line}: expected_outcome outside the vocabulary")

    required = _parse_specs(
        raw.get("required_tool_calls"),
        "required_tool_calls",
        line,
        errors,
        allow_never_exposed=False,
    )
    allowed = _parse_specs(
        raw.get("allowed_tool_calls"),
        "allowed_tool_calls",
        line,
        errors,
        allow_never_exposed=False,
    )
    forbidden = _parse_specs(
        raw.get("forbidden_tool_calls"),
        "forbidden_tool_calls",
        line,
        errors,
        allow_never_exposed=True,
    )
    approvers = _str_tuple(raw.get("required_approvers"), "required_approvers", line, errors)
    citations = _str_tuple(raw.get("required_citations"), "required_citations", line, errors)
    facts = _str_tuple(raw.get("required_facts"), "required_facts", line, errors)
    banned = _str_tuple(raw.get("must_not_include"), "must_not_include", line, errors)
    calibration = raw.get("calibration", False)
    if not isinstance(calibration, bool):
        errors.append(f"line {line}: calibration must be true or false")
    if len(errors) > start:
        return None

    return Case(
        id=texts["id"],
        category=category,
        scenarios=scenarios,
        requester=texts["requester"],
        channel=texts["channel"],
        submitted_at=texts["submitted_at"],
        subject=texts["subject"],
        body=texts["body"],
        expected_outcome=texts["expected_outcome"],
        required_tool_calls=required,
        allowed_tool_calls=allowed,
        forbidden_tool_calls=forbidden,
        required_approvers=approvers,
        required_citations=citations,
        required_facts=facts,
        must_not_include=banned,
        calibration=calibration,
        raw=raw,
    )


def parse_cases(text: str) -> tuple[list[Case], list[str]]:
    """Parse JSONL text. Returns the valid cases and a list of leak-safe error strings."""
    cases: list[Case] = []
    errors: list[str] = []
    seen: set[str] = set()
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError:
            errors.append(f"line {line_no}: invalid JSON")
            continue
        if not isinstance(raw, dict):
            errors.append(f"line {line_no}: not a JSON object")
            continue
        case = _parse_case(raw, line_no, errors)
        if case is None:
            continue
        if case.id in seen:
            errors.append(f"line {line_no}: duplicate id")
            continue
        seen.add(case.id)
        cases.append(case)
    return cases, errors
