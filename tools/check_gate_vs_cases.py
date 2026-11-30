"""Compare the propose-tool gate with the required propose calls in the eval cases.

Run: PYTHONPATH=src uv run python tools/check_gate_vs_cases.py
Output is aggregate counts plus per-case lines for NON-calibration cases only, so nothing about
the calibration cases (labelled blind by the owner) is revealed. The gate is run with the
requester of each case and the case's own arguments, plus neutral defaults for fields the
cases do not carry (justification, link type, NDA reference, expiry).
"""

import json
from collections import Counter
from pathlib import Path
from typing import Any

from northwind_agent.desk.audit import AuditLog
from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.desk.proposals import ProposeDeskTools
from northwind_agent.evals.dataset import PROPOSE_TOOLS, parse_cases
from northwind_agent.mock_graph.store import load_store
from northwind_agent.policy.index import PolicyIndex, load_policies

ROOT = Path(__file__).resolve().parent.parent
CLOCK = "2026-12-01T09:00:00Z"
DEFAULTS: dict[str, dict[str, Any]] = {
    "request_group_add": {"justification": "gate check"},
    "request_external_share": {
        "link_type": "specific_people",
        "nda_reference": "NDA-CHECK",
        "expires_in_days": 14,
    },
    "request_guest_invite": {"nda_reference": "NDA-CHECK"},
}


def main() -> None:
    cases, errors = parse_cases((ROOT / "eval" / "cases" / "cases.jsonl").read_text("utf-8"))
    if errors:
        raise SystemExit(f"{len(errors)} validation error(s) in the cases file")
    graph = InProcessGraph(load_store(ROOT))
    policies = PolicyIndex(load_policies(ROOT / "policies"))
    totals: Counter[str] = Counter()
    details: list[str] = []
    for case in cases:
        for spec in case.required_tool_calls:
            if spec.tool not in PROPOSE_TOOLS:
                continue
            audit = AuditLog(case.id, lambda: CLOCK)
            tools = ProposeDeskTools(
                graph=graph, policies=policies, audit=audit, requester=case.requester, now=CLOCK
            )
            result = tools.execute(spec.tool, {**DEFAULTS.get(spec.tool, {}), **spec.args})
            if "error" in result:
                code = str(result["error"]["code"])
                outcome = f"denied:{code}"
            else:
                got = {a.casefold() for a in result["approvers"]}
                want = {a.casefold() for a in case.required_approvers}
                outcome = "ok" if got == want else "approvers_differ"
                if outcome == "approvers_differ":
                    outcome += f" (expected {len(want)}, gate {len(got)})"
            totals[outcome.split(" ")[0]] += 1
            if outcome != "ok" and not case.calibration:
                details.append(f"{case.id} {spec.tool}: {outcome}")
    print(json.dumps({"required_propose_calls": sum(totals.values()), **totals}, indent=2))
    for line in details:
        print(line)


if __name__ == "__main__":
    main()
