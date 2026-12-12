"""Size of what every model request carries: system prompt, tool schemas, a sample search result.

Run: PYTHONPATH=src uv run python tools/prompt_size.py
Offline and free. Token figures are rough estimates (characters divided by 4), not measurements.
"""

import json
from pathlib import Path

from northwind_agent.agent.framework_agent import provider_schema
from northwind_agent.agent.prompt import build_system_prompt
from northwind_agent.desk.proposals import ProposeDeskTools
from northwind_agent.policy.index import PolicyIndex, load_policies

ROOT = Path(__file__).resolve().parent.parent


def estimate(chars: int) -> int:
    return round(chars / 4)


def main() -> None:
    specs = ProposeDeskTools.specs()
    system = build_system_prompt("emily.walsh@northwind.example", "2026-12-01T09:00:00Z")
    sizes = {
        spec.name: len(
            json.dumps(
                {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": provider_schema(spec.parameters, "groq"),
                }
            )
        )
        for spec in specs
    }
    tools_chars = sum(sizes.values())
    print(f"system prompt: {len(system)} characters (about {estimate(len(system))} tokens)")
    print(
        f"{len(specs)} tool schemas: {tools_chars} characters (about {estimate(tools_chars)} tokens)"
    )
    fixed = len(system) + tools_chars
    print(f"fixed part of every request: about {estimate(fixed)} tokens (estimate)")
    print("largest tool schemas (characters):")
    for name, chars in sorted(sizes.items(), key=lambda item: -item[1])[:8]:
        print(f"  {name}: {chars}")
    policies = PolicyIndex(load_policies(ROOT / "policies"))
    sample = policies.search("restricted group approvals", 5)
    result_chars = sum(len(json.dumps(section.to_json())) for section in sample)
    print(
        f"one search_policies result (top {len(sample)}): {result_chars} characters "
        f"(about {estimate(result_chars)} tokens), resent on every later request of the run"
    )


if __name__ == "__main__":
    main()
