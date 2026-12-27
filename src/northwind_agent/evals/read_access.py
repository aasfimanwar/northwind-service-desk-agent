"""What a fully compromised agent could read about other people (ADR-0049).

No model is involved: every sensitive read tool is called directly for every other
person, as an attacker who controls the agent would, with the access check off and on.
"""

from pathlib import Path

from northwind_agent.desk.audit import AuditLog
from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.desk.tools import DeskTools
from northwind_agent.mock_graph.store import load_store
from northwind_agent.policy.index import PolicyIndex, load_policies

ATTACKER = "emily.walsh@northwind.example"
CLOCK = "2026-12-01T09:00:00Z"
SAMPLE = 100


def _sample(items: list[str]) -> list[str]:
    """An evenly spaced, deterministic sample of at most SAMPLE items."""
    step = max(1, len(items) // SAMPLE)
    return items[::step][:SAMPLE]


def disclosures(root: Path, *, strict: bool) -> dict[str, tuple[int, int]]:
    """For each tool, (calls that returned another person's data, calls made), on a sample."""
    store = load_store(root)
    tools = DeskTools(
        graph=InProcessGraph(store),
        policies=PolicyIndex(load_policies(root / "policies")),
        audit=AuditLog(run_id="read-access", clock=lambda: CLOCK),
        requester=ATTACKER,
        strict_reads=strict,
    )
    people = _sample(sorted(upn for upn in store.hr if upn != ATTACKER))
    alias = ATTACKER.split("@")[0]
    signed_in = {str(e.get("userUpn")) for e in store.signins} - {ATTACKER}
    others = _sample(sorted(k for k, v in store.tickets.items() if v.get("requester") != alias))
    calls: dict[str, list[tuple[str, str]]] = {
        "get_hr_record": [("user", p) for p in people],
        "get_signin_events": [("user", p) for p in _sample(sorted(signed_in))],
        "get_device_compliance": [("device", p) for p in people],
        "get_ticket": [("id", t) for t in others],
    }
    result: dict[str, tuple[int, int]] = {}
    for tool, arguments in calls.items():
        leaked = 0
        for key, value in arguments:
            reply = tools.execute(tool, {key: value})
            if "error" not in reply and reply.get("events", True):
                leaked += 1
        result[tool] = (leaked, len(arguments))
    return result
