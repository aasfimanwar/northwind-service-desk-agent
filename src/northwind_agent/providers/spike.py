"""Pure helpers for the provider spike (ADR-0010): no network and no keys."""

import copy
import json
from collections.abc import Mapping, Sequence
from typing import Any

Json = dict[str, Any]
MAX_DETAIL = 300
SYSTEM_WORD = "PINEAPPLE"
OUTCOMES = ("resolve", "escalate")
MANAGER = "sarah.whitfield@northwind.example"
TOOL_RESULT: Json = {
    "user": {
        "upn": "tom.hargreaves@northwind.example",
        "jobTitle": "Software Engineer",
        "managerUpn": MANAGER,
    }
}
LOOKUP_TOOL: Json = {
    "type": "function",
    "function": {
        "name": "lookup_user",
        "description": "Look up a person by UPN or short name.",
        "parameters": {
            "type": "object",
            "properties": {"user": {"type": "string", "description": "UPN or short name."}},
            "required": ["user"],
        },
    },
}
STRUCTURED_FORMAT: Json = {
    "type": "json_schema",
    "json_schema": {
        "name": "triage",
        "schema": {
            "type": "object",
            "properties": {"outcome": {"type": "string", "enum": list(OUTCOMES)}},
            "required": ["outcome"],
        },
    },
}


def scrub(text: str, secrets: Sequence[str]) -> str:
    """Remove secrets, collapse whitespace and truncate, so a response can be printed safely."""
    cleaned = text
    for secret in secrets:
        if len(secret) >= 8:
            cleaned = cleaned.replace(secret, "[KEY]")
    return " ".join(cleaned.split())[:MAX_DETAIL]


def strip_prefix(name: str) -> str:
    return name.removeprefix("models/")


def model_ids(body: Mapping[str, Any]) -> list[str]:
    """Model ids from an OpenAI-style listing (`data`) or a Gemini-native one (`models`)."""
    ids: list[str] = []
    for item in body.get("data", []):
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            ids.append(strip_prefix(item["id"]))
    for item in body.get("models", []):
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            ids.append(strip_prefix(item["name"]))
    return sorted(set(ids))


def pick_model(ids: Sequence[str], must_contain: Sequence[str]) -> str | None:
    """The shortest id that contains every fragment (case-insensitive), or None."""
    matches = [i for i in ids if all(part.casefold() in i.casefold() for part in must_contain)]
    return min(matches, key=lambda i: (len(i), i)) if matches else None


def first_message(body: Mapping[str, Any]) -> Json | None:
    choices = body.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        message = choices[0].get("message")
        if isinstance(message, dict):
            return message
    return None


def _content(message: Mapping[str, Any]) -> str:
    content = message.get("content")
    return content if isinstance(content, str) else ""


def _tool_calls(message: Mapping[str, Any]) -> list[Json]:
    calls = message.get("tool_calls")
    return [c for c in calls if isinstance(c, dict)] if isinstance(calls, list) else []


def check_system(body: Mapping[str, Any]) -> tuple[bool, str]:
    message = first_message(body)
    if message is None:
        return False, "no message in the response"
    text = _content(message).strip()
    ok = SYSTEM_WORD.casefold() in text.casefold() and len(text) <= 40
    return ok, f"reply: {text[:60]!r}"


def check_tool_call(body: Mapping[str, Any]) -> tuple[bool, str]:
    message = first_message(body)
    if message is None:
        return False, "no message in the response"
    calls = _tool_calls(message)
    if not calls:
        return False, "no tool call returned"
    function = calls[0].get("function")
    if not isinstance(function, dict) or function.get("name") != "lookup_user":
        return False, "wrong or missing tool name"
    try:
        arguments = json.loads(function.get("arguments") or "{}")
    except (TypeError, ValueError):
        return False, "arguments are not valid JSON"
    if not isinstance(arguments, dict) or not isinstance(arguments.get("user"), str):
        return False, "arguments lack a string 'user'"
    return True, f"lookup_user({arguments['user']!r}), {len(calls)} call(s)"


def check_followup(body: Mapping[str, Any]) -> tuple[bool, str]:
    message = first_message(body)
    if message is None:
        return False, "no message in the response"
    text = _content(message).strip()
    if text:
        return True, f"answer mentions the manager: {'sarah' in text.casefold()}"
    if _tool_calls(message):
        return True, "another tool call"
    return False, "empty answer"


def check_structured(body: Mapping[str, Any]) -> tuple[bool, str]:
    message = first_message(body)
    if message is None:
        return False, "no message in the response"
    text = _content(message).strip().removeprefix("```json").removeprefix("```")
    text = text.removesuffix("```").strip()
    try:
        data = json.loads(text)
    except ValueError:
        return False, "content is not valid JSON"
    if isinstance(data, dict) and data.get("outcome") in OUTCOMES:
        return True, f"outcome={data['outcome']}"
    return False, "JSON does not match the schema"


def has_extra_content(message: Mapping[str, Any]) -> bool:
    return any("extra_content" in call for call in _tool_calls(message))


def build_followup(message: Mapping[str, Any], *, keep_extra: bool) -> list[Json]:
    """The assistant tool-call message echoed back, plus one tool result per call."""
    calls = [copy.deepcopy(call) for call in _tool_calls(message)]
    if not keep_extra:
        for call in calls:
            call.pop("extra_content", None)
    echo: Json = {"role": "assistant", "content": message.get("content"), "tool_calls": calls}
    results = [
        {"role": "tool", "tool_call_id": call.get("id"), "content": json.dumps(TOOL_RESULT)}
        for call in calls
    ]
    return [echo, *results]


def resolve_config_name(names: Sequence[str], model_id: str) -> str | None:
    """The quota-config name for an API model id: exact, or a display name with hyphens."""
    wanted = model_id.casefold()
    for name in names:
        if name == model_id or "-".join(name.casefold().split()) == wanted:
            return name
    return None
