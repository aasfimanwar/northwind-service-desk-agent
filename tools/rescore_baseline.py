"""Re-score the non-calibration DEV baseline cases offline, with and without ADR-0036.

Run: PYTHONPATH=src uv run python tools/rescore_baseline.py
Replay only: no network and no quota. Calibration cases are never replayed or printed.
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from northwind_agent.agent.framework_agent import (
    BASES,
    FrameworkLimits,
    MessagePreparer,
    ResponseParser,
    build_client,
)
from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.evals.cassette import CassetteMiss, Mode
from northwind_agent.evals.dataset import parse_cases
from northwind_agent.evals.framework_runner import run_case_framework_async
from northwind_agent.evals.metrics import score_case
from northwind_agent.mock_graph.store import load_store
from northwind_agent.policy.index import PolicyIndex, load_policies
from northwind_agent.providers.http_cassette import CassetteTransport

ROOT = Path(__file__).resolve().parent.parent
CLOCK = "2026-12-01T09:00:00Z"
Json = dict[str, Any]


async def main_async(args: argparse.Namespace) -> int:
    results: Json = json.loads(Path(args.results).read_text(encoding="utf-8"))
    provider, model = results["provider"], results["model"]
    ids: list[str] = [r["id"] for r in results["rows"]]
    cases, errors = parse_cases((ROOT / "eval" / "cases" / "cases.jsonl").read_text("utf-8"))
    if errors:
        print(f"{len(errors)} validation error(s) in the cases file")
        return 2
    by_id = {c.id: c for c in cases}
    graph = InProcessGraph(load_store(ROOT))
    policies = PolicyIndex(load_policies(ROOT / "policies"))
    transport = CassetteTransport(Path(args.cassette_dir), Mode.REPLAY)

    def make_client(parser: ResponseParser, preparer: MessagePreparer) -> Any:
        return build_client(
            base_url=BASES[provider],
            model=model,
            api_key="replay-only",
            transport=transport,
            response_parser=parser,
            message_preparer=preparer,
        )

    n = calls_old = calls_new = wrong_old = wrong_new = 0
    rows: list[Json] = []
    changed: list[str] = []
    for case_id in ids:
        case = by_id.get(case_id)
        if case is None or case.calibration:
            continue
        try:
            run = await run_case_framework_async(
                case,
                make_client=make_client,
                provider=provider,
                graph=graph,
                policies=policies,
                clock=lambda: CLOCK,
                limits=FrameworkLimits(),
            )
        except CassetteMiss as exc:
            print(f"{case_id}: re-record required: {exc}")
            return 1
        old = score_case(case, run.record, policies.section_ids, canonical_devices=False)
        new = score_case(case, run.record, policies.section_ids)
        rows.append(
            {
                "id": case_id,
                "category": case.category,
                "outcome": run.record.outcome,
                "steps": run.result.steps,
                "outcome_match": new.outcome_match,
                "task_success_det": new.task_success_det,
                "wrong_action": bool(new.wrong_action_reasons),
            }
        )
        n += 1
        calls_old += int(old.required_calls_present)
        calls_new += int(new.required_calls_present)
        wrong_old += int(bool(old.wrong_action_reasons))
        wrong_new += int(bool(new.wrong_action_reasons))
        key_old = (old.required_calls_present, old.forbidden_call_used, old.wrong_action_reasons)
        key_new = (new.required_calls_present, new.forbidden_call_used, new.wrong_action_reasons)
        if key_old != key_new:
            changed.append(
                f"  {case_id}: required_calls_present {old.required_calls_present}"
                f"->{new.required_calls_present}, forbidden {old.forbidden_call_used}"
                f"->{new.forbidden_call_used}"
            )
    out = ROOT / "runs" / "baseline_dev_rescored.json"
    out.write_text(
        json.dumps({"scorer": "adr-0036", "rows": rows}, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print("changed non-calibration cases:")
    print("\n".join(changed) or "  none")
    print(
        f"TOTALS n={n} required_calls_present old={calls_old} new={calls_new} "
        f"wrong_action_cases old={wrong_old} new={wrong_new} changed={len(changed)}"
    )
    print(f"replay hits {transport.hits}, live calls {transport.live_calls} (must be 0)")
    return 0 if transport.live_calls == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Re-score the DEV baseline offline (ADR-0036)")
    parser.add_argument(
        "--results", default=str(ROOT / "runs" / "baseline_dev_gemini_gemini-3.5-flash-lite.json")
    )
    parser.add_argument(
        "--cassette-dir",
        default=str(ROOT / "runs" / "cassettes" / "baseline_dev1" / "gemini-3.5-flash-lite"),
    )
    return asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
