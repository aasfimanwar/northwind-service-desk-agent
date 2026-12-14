from dataclasses import replace

import pytest

from northwind_agent.agent.framework_agent import FrameworkLimits
from northwind_agent.agent.prompt import V2_RULES, build_system_prompt


def test_v1_is_the_default_and_has_no_v2_rules() -> None:
    v1 = build_system_prompt("a@x.example", "now")
    assert v1 == build_system_prompt("a@x.example", "now", version="v1")
    assert V2_RULES[0] not in v1


def test_v2_extends_v1_without_changing_it() -> None:
    v1 = build_system_prompt("a@x.example", "now")
    v2 = build_system_prompt("a@x.example", "now", version="v2")
    assert v2.startswith(v1)
    assert all(rule in v2 for rule in V2_RULES)


def test_unknown_version_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown prompt version"):
        build_system_prompt("a@x.example", "now", version="v9")


def test_limits_default_to_v1_and_can_select_v2() -> None:
    assert FrameworkLimits().prompt_version == "v1"
    assert replace(FrameworkLimits(), prompt_version="v2").prompt_version == "v2"
