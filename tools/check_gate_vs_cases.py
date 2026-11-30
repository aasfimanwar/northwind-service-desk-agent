"""Compare the propose-tool gate with the required propose calls in the eval cases.

Run: PYTHONPATH=src uv run python tools/check_gate_vs_cases.py
Each case with required propose calls is run in order against one tool instance with the case's
own requester and arguments (plus neutral defaults for fields the cases do not carry). The
union of the approvers on the approval requests created is compared with required_approvers.
Output is aggregate counts, plus per-case lines for NON-calibration cases only, so nothing
about the calibration cases (labelled blind by the owner) is revealed.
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
    checked = 0
    for case in cases:
        proposals = [s for s in case.required_tool_calls if s.tool in PROPOSE_TOOLS]
        if not proposals:
            continue
        checked += 1
        audit = AuditLog(case.id, lambda: CLOCK)
        tools = ProposeDeskTools(
            graph=graph, policies=policies, audit=audit, requester=case.requester, now=CLOCK
        )
        outcome = "ok"
        note = ""
        for spec in proposals:
            result = tools.execute(spec.tool, {**DEFAULTS.get(spec.tool, {}), **spec.args})
            if "error" in result:
                outcome = f"denied:{result['error']['code']}"
                break
        if outcome == "ok":
            got = sorted({a for req in tools.approvals for a in req.approvers})
            want = sorted(set(case.required_approvers))
            if {g.casefold() for g in got} != {w.casefold() for w in want}:
                outcome = "approvers_differ"
                note = f" expected {want} gate {got}"
        totals[outcome] += 1
        if outcome != "ok" and not case.calibration:
            details.append(f"{case.id}: {outcome}{note}")
    print(json.dumps({"cases_with_propose_calls": checked, **totals}, indent=2))
    for line in details:
        print(line)


if __name__ == "__main__":
    main()
