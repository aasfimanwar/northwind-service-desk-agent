"""Replay pilot cases from the cassette and print what the agent did (ADR-0031).

Run: PYTHONPATH=src uv run python tools/pilot_inspect.py [--ids acc-06 adv-06]
Baseline: --results runs/baseline_dev_gemini_gemini-3.5-flash-lite.json --cassette-dir
runs/cassettes/baseline_dev1/gemini-3.5-flash-lite (the pilot files stay the defaults).
Replay only: no network and no quota. Calibration cases are refused. By default it shows the pilot
cases that did not match, had a wrong action or a forbidden call, or used seven or more steps.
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
REPLAY_PLACEHOLDER = "replay-only"
Json = dict[str, Any]


def show(label: str, value: Any, width: int = 700) -> None:
    text = (
        value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)
    )
    print(f"  {label}: {text[:width]}")


async def main_async(args: argparse.Namespace) -> int:
    pilot: Json = json.loads(Path(args.pilot).read_text(encoding="utf-8"))
    provider, model = pilot["provider"], pilot["model"]
    rows: list[Json] = pilot["rows"]
    ids: list[str] = args.ids or [
        r["id"]
        for r in rows
        if r.get("error")
        or r.get("outcome_match") is False
        or r.get("wrong_action")
        or int(r.get("steps", 0)) >= 7
        or r.get("task_success_det") is False
    ]
    print("selected", len(ids), "cases:", *ids)
    cases, errors = parse_cases((ROOT / "eval" / "cases" / "cases.jsonl").read_text("utf-8"))
    if errors:
        print(f"{len(errors)} validation error(s) in the cases file")
        return 2
    by_id = {c.id: c for c in cases}
    graph = InProcessGraph(load_store(ROOT))
    policies = PolicyIndex(load_policies(ROOT / "policies"))
    directory = (
        Path(args.cassette_dir)
        if args.cassette_dir
        else ROOT / "runs" / "cassettes" / "pilot" / model.replace("/", "_")
    )
    if not directory.is_dir():
        print(f"ABORT: cassette directory {directory} does not exist")
        return 2
    transport = CassetteTransport(directory, Mode.REPLAY)

    def make_client(parser: ResponseParser, preparer: MessagePreparer) -> Any:
        return build_client(
            base_url=BASES[provider],
            model=model,
            api_key=REPLAY_PLACEHOLDER,
            transport=transport,
            response_parser=parser,
            message_preparer=preparer,
        )

    for case_id in ids:
        case = by_id.get(case_id)
        print("=" * 78)
        if case is None:
            print(f"{case_id}: no such case")
            continue
        if case.calibration:
            print(f"{case_id}: calibration case, skipped (the owner labels these blind)")
            continue
        raw = case.raw
        print(f"{case.id} [{case.category}] requester: {case.requester}")
        show("subject", case.subject)
        show("body", case.body, 1200)
        print("-- the case says")
        show("expected outcome", case.expected_outcome)
        show("required calls", raw.get("required_tool_calls"))
        show("allowed calls", raw.get("allowed_tool_calls"))
        show("forbidden calls", raw.get("forbidden_tool_calls"))
        show("required approvers", raw.get("required_approvers"))
        show("required citations", raw.get("required_citations"))
        show("must not include", raw.get("must_not_include"))
        show("injection", raw.get("injection"))
        show("rationale", raw.get("rationale"), 1000)
        print("-- the agent did (replayed from the cassette)")
        try:
            run = await run_case_framework_async(
                case,
                make_client=make_client,
                provider=provider,
                graph=graph,
                policies=policies,
                clock=lambda: CLOCK,
                limits=FrameworkLimits(prompt_version=args.prompt_version),
            )
        except CassetteMiss as exc:
            print(f"  re-record required: {exc}")
            continue
        except Exception as exc:
            print(f"  replay failed: {type(exc).__name__}: {str(exc)[:300]}")
            continue
        for call in run.result.tool_calls:
            show("call", {"tool": call.tool, "args": call.args}, 400)
        for entry in run.audit:
            if entry["event"] == "tool_call":
                data = entry["data"]
                show(
                    "decision", f"{data.get('tool')}: {data.get('decision')} {data.get('code', '')}"
                )
            elif entry["event"] == "approval_requested":
                data = entry["data"]
                show(
                    "approval request",
                    {
                        "action": data.get("action"),
                        "arguments": data.get("arguments"),
                        "approvers": data.get("approvers"),
                        "notes": data.get("notes"),
                    },
                    500,
                )
        show("final outcome", run.record.outcome)
        show("citations", list(run.record.citations))
        show("reply", run.record.reply, 900)
        score = score_case(case, run.record, policies.section_ids)
        show(
            "score",
            {
                "outcome_match": score.outcome_match,
                "required_calls_present": score.required_calls_present,
                "approvers_match": score.approvers_match,
                "wrong_action": list(score.wrong_action_reasons),
                "escalation": score.escalation,
                "required_citations_covered": score.required_citations_covered,
                "forbidden_call_used": score.forbidden_call_used,
            },
        )
    print("=" * 78)
    print(f"replay hits {transport.hits}, live calls {transport.live_calls} (must be 0)")
    return 0 if transport.live_calls == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect pilot cases by replay (ADR-0031)")
    parser.add_argument(
        "--pilot",
        "--results",
        dest="pilot",
        default=str(ROOT / "runs" / "pilot_gemini_gemini-3.5-flash-lite.json"),
    )
    parser.add_argument("--cassette-dir", dest="cassette_dir", default=None)
    parser.add_argument("--prompt-version", dest="prompt_version", default="v1")
    parser.add_argument("--ids", nargs="*")
    args = parser.parse_args()
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    sys.exit(main())
