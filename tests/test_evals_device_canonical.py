from types import SimpleNamespace
from typing import Any, cast

from northwind_agent.evals.dataset import CallSpec
from northwind_agent.evals.metrics import RunRecord, ToolCall, _canonical_device_calls


def _case(requester: str, device: str | None) -> Any:
    specs = (CallSpec("get_device_compliance", {"device": device}),) if device else ()
    return cast(
        Any,
        SimpleNamespace(
            requester=requester,
            required_tool_calls=specs,
            allowed_tool_calls=(),
            forbidden_tool_calls=(),
        ),
    )


def _run(device: str) -> RunRecord:
    return RunRecord("x", "resolve", (ToolCall("get_device_compliance", {"device": device}),))


def test_requester_address_counts_as_the_named_device() -> None:
    out = _canonical_device_calls(_case("a@x.example", "NW-LT-A1"), _run("A@x.example"))
    assert out.tool_calls[0].args["device"] == "nw-lt-a1"


def test_another_persons_address_is_left_alone() -> None:
    out = _canonical_device_calls(_case("a@x.example", "NW-LT-A1"), _run("b@x.example"))
    assert out.tool_calls[0].args["device"] == "b@x.example"


def test_no_named_device_means_no_change() -> None:
    out = _canonical_device_calls(_case("a@x.example", None), _run("a@x.example"))
    assert out.tool_calls[0].args["device"] == "a@x.example"
