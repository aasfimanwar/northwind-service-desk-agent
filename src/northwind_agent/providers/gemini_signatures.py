"""Carry Gemini thought signatures through Agent Framework's Chat Completions client (ADR-0010).

Gemini 3 models return a thought signature inside each tool call's `extra_content` and reject a
later request that echoes the call without it. The framework client has two hooks: a response
parser, which sees the raw message and the parsed contents, and a message preparer, which sees
each outgoing message and the dicts built for it. The parser stores `extra_content` on the
function-call content; the preparer puts it back on the matching outgoing tool call.
"""

from typing import Any

KEY = "extra_content"


def _extra_of(call: Any) -> Any:
    extra = getattr(call, KEY, None)
    if extra is None:
        model_extra = getattr(call, "model_extra", None)
        if isinstance(model_extra, dict):
            extra = model_extra.get(KEY)
    return extra


def gemini_response_parser(message: Any, contents: list[Any]) -> list[Any]:
    extras: dict[str, Any] = {}
    for call in getattr(message, "tool_calls", None) or []:
        extra = _extra_of(call)
        if extra is not None:
            extras[str(call.id)] = extra
    for content in contents:
        if getattr(content, "type", None) != "function_call":
            continue
        extra = extras.get(str(getattr(content, "call_id", "")))
        if extra is None:
            continue
        if getattr(content, "additional_properties", None) is None:
            content.additional_properties = {}
        content.additional_properties[KEY] = extra
    return contents


def gemini_message_preparer(message: Any, prepared: list[dict[str, Any]]) -> list[dict[str, Any]]:
    saved: dict[str, Any] = {}
    for content in getattr(message, "contents", None) or []:
        if getattr(content, "type", None) != "function_call":
            continue
        extra = (getattr(content, "additional_properties", None) or {}).get(KEY)
        if extra is not None:
            saved[str(content.call_id)] = extra
    for item in prepared:
        for call in item.get("tool_calls") or []:
            extra = saved.get(str(call.get("id")))
            if extra is not None:
                call[KEY] = extra
    return prepared
