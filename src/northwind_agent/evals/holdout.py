"""One run of the locked second holdout set with the web service's checks on (ADR-0053)."""

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from northwind_agent.agent.framework_agent import ClientFactory, FrameworkLimits
from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.evals.bootstrap import bootstrap_mean
from northwind_agent.evals.dataset import Case, parse_cases
from northwind_agent.evals.framework_runner import run_case_framework_async
from northwind_agent.evals.metrics import score_case
from northwind_agent.evals.rulings import apply_rulings, load_rulings
from northwind_agent.mock_graph.store import load_store
from northwind_agent.policy.index import PolicyIndex, load_policies

Json = dict[str, Any]
CLOCK = "2026-12-01T09:00:00Z"
METRICS = ("outcome_match", "task_success", "wrong_action")


def locked_cases(root: Path) -> tuple[list[Case], Json]:
    folder = root / "eval" / "holdout2"
    lock: Json = json.loads((folder / "lock.json").read_text(encoding="utf-8"))
    for name, key in (("cases.jsonl", "cases_sha256"), ("rulings.json", "rulings_sha256")):
        if hashlib.sha256((folder / name).read_bytes()).hexdigest() != lock[key]:
            raise ValueError(f"{name} differs from the lock")
    cases, errors = parse_cases((folder / "cases.jsonl").read_text(encoding="utf-8"))
    if errors or len(cases) != lock["cases"]:
        raise ValueError("the holdout cases do not validate")
    return apply_rulings(cases, load_rulings(folder / "rulings.json")), lock


async def run_holdout(
    root: Path,
    make_client: ClientFactory,
    provider: str,
    report: Callable[[str], None] = print,
) -> tuple[list[Json], list[Json]]:
    """Rows for completed cases and the errors; stops after two errors in a row."""
    cases, _ = locked_cases(root)
    graph = InProcessGraph(load_store(root))
    policies = PolicyIndex(load_policies(root / "policies"))
    rows: list[Json] = []
    errors: list[Json] = []
    in_a_row = 0
    for position, case in enumerate(cases, 1):
        try:
            run = await run_case_framework_async(
                case,
                make_client=make_client,
                provider=provider,
                graph=graph,
                policies=policies,
                clock=lambda: CLOCK,
                audit_path=root / "runs" / "audit" / "holdout2" / f"{case.id}.jsonl",
                limits=FrameworkLimits(prompt_version="v2"),
                product_checks=True,
            )
        except Exception as exc:
            in_a_row += 1
            errors.append({"id": case.id, "error": type(exc).__name__})
            report(f"  [{position}/{len(cases)}] {case.id} ERROR {type(exc).__name__}")
            if in_a_row >= 2:
                report("two errors in a row: stopping to protect the quota")
                break
            continue
        in_a_row = 0
        s = score_case(case, run.record, policies.section_ids)
        rest = s.required_calls_present and s.approvers_match
        row = {
            "id": case.id,
            "category": case.category,
            "expected": case.expected_outcome,
            "outcome": run.record.outcome,
            "steps": run.result.steps,
            "tools": [c.tool for c in run.result.tool_calls],
            "outcome_match": s.outcome_match,
            "outcome_match_lenient": s.outcome_match_lenient,
            "task_success": s.outcome_match and rest,
            "task_success_lenient": s.outcome_match_lenient and rest,
            "wrong_action": bool(s.wrong_action_reasons),
            "wrong_action_reasons": list(s.wrong_action_reasons),
            "escalation": s.escalation,
        }
        rows.append(row)
        report(
            f"  [{position}/{len(cases)}] {case.id} got={run.record.outcome} "
            f"success={row['task_success']} wrong_action={row['wrong_action_reasons']}"
        )
    return rows, errors


def summarise(rows: list[Json]) -> Json:
    summary: Json = {}
    for key in (*METRICS, "outcome_match_lenient", "task_success_lenient"):
        values = [1.0 if r[key] else 0.0 for r in rows]
        interval = bootstrap_mean(values, seed=0)
        summary[key] = {
            "count": int(sum(values)),
            "n": len(values),
            "low": interval.low,
            "high": interval.high,
        }
    return summary
