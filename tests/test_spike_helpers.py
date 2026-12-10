import json
from typing import Any

from northwind_agent.providers import spike

Json = dict[str, Any]


def reply(content: str | None = None, tool_calls: list[Json] | None = None) -> Json:
    message: Json = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return {"choices": [{"message": message}]}


def tool_call(arguments: str = '{"user": "tom.hargreaves"}', extra: bool = False) -> Json:
    call: Json = {
        "id": "call-1",
        "type": "function",
        "function": {"name": "lookup_user", "arguments": arguments},
    }
    if extra:
        call["extra_content"] = {"google": {"thought_signature": "opaque"}}
    return call


def test_scrub_removes_keys_collapses_whitespace_and_truncates() -> None:
    fake_value = "fake-secret-value-123456"
    text = f"error:  bad key {fake_value}\nretry"
    cleaned = spike.scrub(text, [fake_value, "short"])
    assert fake_value not in cleaned
    assert cleaned == "error: bad key [KEY] retry"
    assert len(spike.scrub("x" * 1000, [])) == spike.MAX_DETAIL
    assert "short" in spike.scrub("a short note", ["short"])


def test_model_ids_read_both_listing_shapes_and_strip_the_prefix() -> None:
    openai_style = {"data": [{"id": "openai/gpt-oss-120b"}, {"id": "qwen/qwen3-27b"}, {"x": 1}]}
    native = {"models": [{"name": "models/gemini-a"}, {"name": "models/gemini-a"}]}
    assert spike.model_ids(openai_style) == ["openai/gpt-oss-120b", "qwen/qwen3-27b"]
    assert spike.model_ids(native) == ["gemini-a"]
    assert spike.model_ids({}) == []


def test_pick_model_takes_the_shortest_match_and_none_when_absent() -> None:
    ids = ["gemini-3.5-flash-lite-preview-12", "gemini-3.5-flash-lite", "gemini-3.5-flash"]
    assert spike.pick_model(ids, ("3.5", "FLASH-LITE")) == "gemini-3.5-flash-lite"
    assert spike.pick_model(ids, ("9.9",)) is None


def test_system_instruction_check() -> None:
    assert spike.check_system(reply("PINEAPPLE"))[0]
    assert spike.check_system(reply("  pineapple.\n"))[0]
    assert not spike.check_system(reply("Hello! How can I help you today with pineapples?"))[0]
    assert not spike.check_system({})[0]


def test_tool_call_check() -> None:
    assert spike.check_tool_call(reply(None, [tool_call()]))[0]
    assert not spike.check_tool_call(reply("I will look it up"))[0]
    assert not spike.check_tool_call(reply(None, [tool_call("not json")]))[0]
    assert not spike.check_tool_call(reply(None, [tool_call('{"name": "x"}')]))[0]


def test_followup_and_structured_checks() -> None:
    assert spike.check_followup(reply("Sarah Whitfield is the manager."))[0]
    assert spike.check_followup(reply(None, [tool_call()]))[0]
    assert not spike.check_followup(reply(""))[0]
    assert spike.check_structured(reply('{"outcome": "resolve"}'))[0]
    assert spike.check_structured(reply('```json\n{"outcome": "escalate"}\n```'))[0]
    assert not spike.check_structured(reply('{"outcome": "maybe"}'))[0]
    assert not spike.check_structured(reply("resolve"))[0]


def test_followup_keeps_or_strips_extra_content_and_answers_every_call() -> None:
    message: Json = {"role": "assistant", "content": None, "tool_calls": [tool_call(extra=True)]}
    assert spike.has_extra_content(message)
    kept = spike.build_followup(message, keep_extra=True)
    stripped = spike.build_followup(message, keep_extra=False)
    assert "extra_content" in kept[0]["tool_calls"][0]
    assert "extra_content" not in stripped[0]["tool_calls"][0]
    assert "extra_content" in message["tool_calls"][0]  # the original is not modified
    assert kept[1]["role"] == "tool"
    assert kept[1]["tool_call_id"] == "call-1"
    assert spike.MANAGER in json.loads(kept[1]["content"])["user"]["managerUpn"]
    assert not spike.has_extra_content({"tool_calls": [tool_call()]})


def test_resolve_config_name_matches_exact_and_display_names() -> None:
    names = ["Gemini 3.5 Flash Lite", "Gemini 4 Hydrogen", "openai/gpt-oss-120b"]
    assert spike.resolve_config_name(names, "gemini-3.5-flash-lite") == "Gemini 3.5 Flash Lite"
    assert spike.resolve_config_name(names, "gemini-4-hydrogen") == "Gemini 4 Hydrogen"
    assert spike.resolve_config_name(names, "openai/gpt-oss-120b") == "openai/gpt-oss-120b"
    assert spike.resolve_config_name(names, "gemini-9") is None
