from northwind_agent.agent.prompt import build_system_prompt


def test_the_prompt_tells_the_agent_to_route_when_a_policy_says_so() -> None:
    prompt = build_system_prompt("tom.hargreaves@northwind.example", "2026-12-01T09:00:00Z")
    assert "routed to a team" in prompt
    assert "escalate to that team" in prompt
