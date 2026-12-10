from types import SimpleNamespace
from typing import Any

from northwind_agent.providers.gemini_signatures import (
    gemini_message_preparer,
    gemini_response_parser,
)

SIGNATURE = {"google": {"thought_signature": "opaque"}}


def function_call(call_id: str, properties: dict[str, Any] | None = None) -> Any:
    return SimpleNamespace(type="function_call", call_id=call_id, additional_properties=properties)


def test_parser_stores_the_signature_from_an_attribute_and_from_model_extra() -> None:
    message = SimpleNamespace(
        tool_calls=[
            SimpleNamespace(id="c1", extra_content=SIGNATURE),
            SimpleNamespace(id="c2", model_extra={"extra_content": SIGNATURE}),
        ]
    )
    contents = [function_call("c1", {}), function_call("c2", {}), SimpleNamespace(type="text")]
    result = gemini_response_parser(message, contents)
    assert result is contents
    assert contents[0].additional_properties["extra_content"] == SIGNATURE
    assert contents[1].additional_properties["extra_content"] == SIGNATURE


def test_parser_creates_missing_properties_and_ignores_calls_without_signatures() -> None:
    message = SimpleNamespace(
        tool_calls=[SimpleNamespace(id="c1", extra_content=SIGNATURE), SimpleNamespace(id="c2")]
    )
    contents = [function_call("c1", None), function_call("c2", {}), function_call("c3", {})]
    gemini_response_parser(message, contents)
    assert contents[0].additional_properties == {"extra_content": SIGNATURE}
    assert contents[1].additional_properties == {}
    assert contents[2].additional_properties == {}
    assert gemini_response_parser(SimpleNamespace(), []) == []


def test_preparer_restores_the_signature_on_the_matching_outgoing_call_only() -> None:
    message = SimpleNamespace(
        contents=[function_call("c1", {"extra_content": SIGNATURE}), SimpleNamespace(type="text")]
    )
    tool_message = {"role": "tool", "tool_call_id": "c1", "content": "x"}
    prepared: list[dict[str, Any]] = [
        {
            "role": "assistant",
            "tool_calls": [{"id": "c1", "type": "function"}, {"id": "c2", "type": "function"}],
        },
        dict(tool_message),
    ]
    result = gemini_message_preparer(message, prepared)
    assert result[0]["tool_calls"][0]["extra_content"] == SIGNATURE
    assert "extra_content" not in result[0]["tool_calls"][1]
    assert result[1] == tool_message


def test_round_trip_through_both_hooks() -> None:
    raw = SimpleNamespace(tool_calls=[SimpleNamespace(id="c1", extra_content=SIGNATURE)])
    contents = gemini_response_parser(raw, [function_call("c1", {})])
    outgoing = gemini_message_preparer(
        SimpleNamespace(contents=contents), [{"role": "assistant", "tool_calls": [{"id": "c1"}]}]
    )
    assert outgoing[0]["tool_calls"][0]["extra_content"] == SIGNATURE
