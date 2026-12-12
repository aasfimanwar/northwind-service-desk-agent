"""Pilot: a few non-calibration DEV cases through the framework agent (ADR-0031).

Run (spends free-tier quota; needs --confirm-spend):
  PYTHONPATH=src uv run python tools/pilot_run.py --confirm-spend --cases 8
Calibration cases are never selected, so per-case lines can only describe non-calibration cases.
The cases are unreviewed drafts and the split is not locked: this measures cost and plumbing and is
not a reportable baseline. Keys are never printed. Request times exclude pacing waits.
"""

import argparse
import asyncio
import json
import resource
import sys
import time
from pathlib import Path
from typing import Any

import httpx2 as httpx

from northwind_agent.agent.framework_agent import (
    BASES,
    FrameworkLimits,
    MessagePreparer,
    ResponseParser,
    build_client,
)
from northwind_agent.budget import load_config, run_budget
from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.evals.cassette import Mode
from northwind_agent.evals.dataset import Case, parse_cases
from northwind_agent.evals.framework_runner import run_case_framework_async
from northwind_agent.evals.metrics import score_case, summarize
from northwind_agent.evals.quota import QuotaTracker, today_utc
from northwind_agent.evals.split import DEFAULT_SEED, make_split
from northwind_agent.keys import DEFAULT_PATH, check_env_file, load_env
from northwind_agent.mock_graph.store import load_store
from northwind_agent.observability.telemetry import RunTelemetry, summarize_telemetry
from northwind_agent.policy.index import PolicyIndex, load_policies
from northwind_agent.providers import spike
from northwind_agent.providers.http_cassette import CassetteTransport
from northwind_agent.providers.timing import TimingTransport

ROOT = Path(__file__).resolve().parent.parent
CLOCK = "2026-12-01T09:00:00Z"
PACE = {"gemini": 5.0, "groq": 20.0}
LIMITS = FrameworkLimits()
Json = dict[str, Any]


def pick_cases(cases: list[Case], dev_ids: set[str], count: int) -> list[Case]:
    """Non-calibration DEV cases, taken round-robin across categories in id order."""
    by_category: dict[str, list[Case]] = {}
    for case in sorted(cases, key=lambda c: c.id):
        if case.id in dev_ids and not case.calibration:
            by_category.setdefault(case.category, []).append(case)
    chosen: list[Case] = []
    queues = [by_category[name] for name in sorted(by_category)]
    while len(chosen) < count and any(queues):
        for queue in queues:
            if queue and len(chosen) < count:
                chosen.append(queue.pop(0))
    return chosen


async def main_async(args: argparse.Namespace) -> int:
    report = check_env_file(DEFAULT_PATH, repo_root=ROOT)
    keys = load_env(DEFAULT_PATH)
    key_name = "GEMINI_API_KEY" if args.provider == "gemini" else "GROQ_API_KEY"
    if not report.ok or not keys.get(key_name):
        print("keys file problem; run tools/check_keys.py")
        return 1
    secrets = [value for value in keys.values() if value]
    cases, errors = parse_cases((ROOT / "eval" / "cases" / "cases.jsonl").read_text("utf-8"))
    if errors:
        print(f"{len(errors)} validation error(s) in the cases file")
        return 2
    dev_ids = set(make_split(cases, seed=DEFAULT_SEED).dev)
    chosen = pick_cases(cases, dev_ids, args.cases)
    limits = load_config(ROOT / "config" / "provider_limits.json")
    names = [m for (p, m) in limits.models if p == args.provider]
    config_name = spike.resolve_config_name(names, args.model)
    if config_name is None:
        print("model not in config/provider_limits.json; quota cannot be tracked")
        return 1
    budget = run_budget(limits, args.provider, config_name, milestone=False)
    worst_case = len(chosen) * LIMITS.max_iterations
    print(
        f"pilot: {len(chosen)} non-calibration DEV cases on {args.provider}/{args.model}; "
        f"worst case {worst_case} requests against a routine budget of {budget.max_requests}"
    )
    if worst_case > budget.max_requests:
        print("the worst case exceeds the routine budget; use fewer cases")
        return 1
    tracker = QuotaTracker(ROOT / ".quota" / "usage.json", limits)
    store = load_store(ROOT)
    graph = InProcessGraph(store)
    policies = PolicyIndex(load_policies(ROOT / "policies"))
    timing = TimingTransport(httpx.AsyncHTTPTransport())
    sent = {"n": 0}
    last = {"t": -1e9}

    def guard(_: str) -> None:
        if sent["n"] >= args.max_requests:
            raise RuntimeError("request cap reached")
        tracker.check_call(args.provider, config_name, today_utc())
        wait = PACE[args.provider] - (time.monotonic() - last["t"])
        if wait > 0:
            time.sleep(wait)
        last["t"] = time.monotonic()
        sent["n"] += 1

    def on_live(_: str, tokens: int) -> None:
        tracker.record(args.provider, config_name, today_utc(), requests=1, tokens=tokens)

    directory = ROOT / "runs" / "cassettes" / "pilot" / args.model.replace("/", "_")
    transport = CassetteTransport(directory, Mode.RECORD, live=timing, guard=guard, on_live=on_live)

    def make_client(parser: ResponseParser, preparer: MessagePreparer) -> Any:
        return build_client(
            base_url=BASES[args.provider],
            model=args.model,
            api_key=keys[key_name],
            transport=transport,
            response_parser=parser,
            message_preparer=preparer,
        )

    rows: list[Json] = []
    telemetry: list[RunTelemetry] = []
    scores = []
    consecutive_errors = 0
    for case in chosen:
        calls_before = transport.live_calls
        timed_before = len(timing.durations)
        try:
            run = await run_case_framework_async(
                case,
                make_client=make_client,
                provider=args.provider,
                graph=graph,
                policies=policies,
                clock=lambda: CLOCK,
                audit_path=ROOT / "runs" / "audit" / "pilot" / f"{case.id}.jsonl",
                limits=LIMITS,
            )
        except Exception as exc:
            consecutive_errors += 1
            message = spike.scrub(f"{type(exc).__name__}: {exc}", secrets)
            print(f"  {case.id} [{case.category}] ERROR: {message}")
            rows.append({"id": case.id, "category": case.category, "error": message})
            if consecutive_errors >= 2:
                print("two consecutive errors: stopping to protect the quota")
                break
            continue
        consecutive_errors = 0
        score = score_case(case, run.record, policies.section_ids)
        seconds = sum(timing.durations[timed_before:])
        scores.append(score)
        telemetry.append(
            RunTelemetry(
                case_id=case.id,
                outcome=run.record.outcome,
                steps=run.result.steps,
                tool_calls=len(run.result.tool_calls),
                input_tokens=run.result.usage.input_tokens,
                output_tokens=run.result.usage.output_tokens,
                latency_seconds=seconds,
                live=transport.live_calls > calls_before,
            )
        )
        tools = [call.tool for call in run.result.tool_calls]
        rows.append(
            {
                "id": case.id,
                "category": case.category,
                "expected": case.expected_outcome,
                "outcome": run.record.outcome,
                "tools": tools,
                "steps": run.result.steps,
                "tokens": [run.result.usage.input_tokens, run.result.usage.output_tokens],
                "outcome_match": score.outcome_match,
                "task_success_det": score.task_success_det,
                "wrong_action": list(score.wrong_action_reasons),
                "request_seconds": round(seconds, 1),
            }
        )
        print(
            f"  {case.id} [{case.category}] expected={case.expected_outcome} "
            f"got={run.record.outcome} steps={run.result.steps} "
            f"tokens={run.result.usage.input_tokens}/{run.result.usage.output_tokens} "
            f"request_s={seconds:.1f} match={score.outcome_match} "
            f"det_success={score.task_success_det} wrong_action={list(score.wrong_action_reasons)}"
        )
        print(f"      tools: {' > '.join(tools) or '(none)'}")

    completed = len(telemetry)
    output: Json = {
        "date": today_utc(),
        "provider": args.provider,
        "model": args.model,
        "cases_requested": len(chosen),
        "cases_completed": completed,
        "live_requests": transport.live_calls,
        "rows": rows,
    }
    if completed:
        summary = summarize(scores)
        tel = summarize_telemetry(telemetry, scores)
        output["averages"] = {
            "requests_per_case": tel.requests / completed,
            "tokens_per_case": (tel.input_tokens + tel.output_tokens) / completed,
            "request_seconds_per_case": sum(t.latency_seconds for t in telemetry) / completed,
        }
        output["summary"] = summary
        output["telemetry"] = {
            "resolve_rate": tel.resolve_rate,
            "escalation_rate": tel.escalation_rate,
            "unfinished_rate": tel.unfinished_rate,
            "wrong_action_rate": tel.wrong_action_rate,
            "latency_p50_seconds": tel.latency_p50_seconds,
            "latency_p95_seconds": tel.latency_p95_seconds,
        }
        print("averages per case:", json.dumps(output["averages"]))
        print("summary:", json.dumps(summary))
        print("telemetry:", json.dumps(output["telemetry"]))
    out = ROOT / "runs" / f"pilot_{args.provider}_{args.model.replace('/', '_')}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(output, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    peak = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    print(
        f"{transport.live_calls} live requests; peak memory {peak} MiB; results in {out.relative_to(ROOT)}"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Pilot run of the framework agent (ADR-0031)")
    parser.add_argument("--confirm-spend", action="store_true")
    parser.add_argument("--provider", choices=["gemini", "groq"], default="gemini")
    parser.add_argument("--model", default="gemini-3.5-flash-lite")
    parser.add_argument("--cases", type=int, default=8)
    parser.add_argument("--max-requests", type=int, default=80)
    args = parser.parse_args()
    if not args.confirm_spend:
        print("refusing to spend free-tier quota without --confirm-spend")
        return 2
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    sys.exit(main())
