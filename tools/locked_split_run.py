"""One run of the framework agent on the locked test split (ADR-0046).

The split lock (eval/split.lock.json) is verified first; any problem stops the run before a
request is sent. Each prompt version is run once:
  PYTHONPATH=src uv run python tools/locked_split_run.py --prompt-version v1 --dry-run
  PYTHONPATH=src uv run python tools/locked_split_run.py --prompt-version v1 --confirm-spend
A complete results file blocks a second run. After a partial run, --resume-partial continues
from the recorded cassette without re-sending anything already recorded. Keys are never
printed. Derived from tools/v2_run.py; keep the two in step.
"""

import argparse
import asyncio
import hashlib
import json
import resource
import shutil
import subprocess
import sys
import time
from collections import Counter
from dataclasses import replace
from importlib import metadata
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
from northwind_agent.agent.prompt import build_system_prompt
from northwind_agent.budget import load_config
from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.desk.proposals import ProposeDeskTools
from northwind_agent.evals.bootstrap import bootstrap_mean
from northwind_agent.evals.cassette import Mode
from northwind_agent.evals.dataset import parse_cases
from northwind_agent.evals.framework_runner import run_case_framework_async
from northwind_agent.evals.locked_run import locked_test_cases, refusal
from northwind_agent.evals.metrics import CaseScore, score_case, summarize
from northwind_agent.evals.quota import QuotaTracker, today_utc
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


def commit_state() -> Json:
    git_path = shutil.which("git")

    def git(*git_args: str) -> str:
        if git_path is None:
            return ""
        # Fixed strings only; no ticket or user text reaches this call.
        done = subprocess.run(  # noqa: S603
            [git_path, *git_args], cwd=ROOT, capture_output=True, text=True, check=False
        )
        return done.stdout.strip()

    return {
        "commit": git("rev-parse", "--short", "HEAD") or "unknown",
        "tree_clean": (git("status", "--porcelain") == "") if git_path else None,
    }


def interval(values: list[float]) -> Json:
    result = bootstrap_mean(values, seed=0)
    return {"estimate": result.estimate, "low": result.low, "high": result.high, "n": result.n}


def fingerprint(version: str) -> str:
    tools = [
        {"name": s.name, "description": s.description, "parameters": s.parameters}
        for s in ProposeDeskTools.specs()
    ]
    text = build_system_prompt("requester", "now", version=version) + json.dumps(
        tools, sort_keys=True
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def pilot_averages(provider: str, model: str) -> tuple[float, float]:
    path = ROOT / "runs" / f"pilot_{provider}_{model.replace('/', '_')}.json"
    if not path.exists():
        raise SystemExit("no pilot file: run tools/pilot_run.py first")
    averages = json.loads(path.read_text(encoding="utf-8")).get("averages")
    if not averages:
        raise SystemExit("the pilot file has no averages")
    return float(averages["requests_per_case"]), float(averages["tokens_per_case"])


async def main_async(args: argparse.Namespace) -> int:
    report = check_env_file(DEFAULT_PATH, repo_root=ROOT)
    keys = load_env(DEFAULT_PATH)
    key_name = "GEMINI_API_KEY" if args.provider == "gemini" else "GROQ_API_KEY"
    if not report.ok or not keys.get(key_name):
        print("keys file problem; run tools/check_keys.py")
        return 1
    secrets = [value for value in keys.values() if value]
    cases_bytes = (ROOT / "eval" / "cases" / "cases.jsonl").read_bytes()
    cases, errors = parse_cases(cases_bytes.decode("utf-8"))
    if errors:
        print(f"{len(errors)} validation error(s) in the cases file")
        return 2
    lock_path = ROOT / "eval" / "split.lock.json"
    if not lock_path.exists():
        print("no split lock; nothing was sent")
        return 2
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    test_cases, problems = locked_test_cases(cases, cases_bytes, lock)
    if problems:
        print("the locked split cannot be used; nothing was sent:")
        for problem in problems:
            print(f"  {problem}")
        return 2
    rulings_file = ROOT / "eval" / "outcome_rulings.json"
    rulings_sha = hashlib.sha256(rulings_file.read_bytes()).hexdigest()
    model_key = args.model.replace("/", "_")
    out = ROOT / "runs" / f"test_{args.prompt_version}_{args.provider}_{model_key}.json"
    previous = json.loads(out.read_text("utf-8")) if out.exists() else None
    blocked = refusal(previous, resume_partial=args.resume_partial)
    if blocked is not None:
        print(f"{blocked}; nothing was sent")
        return 2
    limits = load_config(ROOT / "config" / "provider_limits.json")
    names = [m for (p, m) in limits.models if p == args.provider]
    config_name = spike.resolve_config_name(names, args.model)
    if config_name is None:
        print("model not in config/provider_limits.json; quota cannot be tracked")
        return 1
    requests_avg, tokens_avg = pilot_averages(args.provider, args.model)
    tracker = QuotaTracker(ROOT / ".quota" / "usage.json", limits)
    pre = tracker.preflight(
        args.provider,
        config_name,
        today_utc(),
        planned_cases=len(test_cases),
        avg_requests_per_case=requests_avg,
        avg_tokens_per_case=tokens_avg,
        milestone=True,
    )
    calibration_count = sum(1 for c in test_cases if c.calibration)
    print(
        f"test run ({args.prompt_version}): {len(test_cases)} locked test cases on "
        f"{args.provider}/{args.model}; projected {pre.projected_requests} requests and "
        f"{pre.projected_tokens} tokens; milestone budget {pre.run_request_budget} requests; "
        f"{pre.daily_requests_left} left today; minimum {pre.minimum_wall_seconds / 60:.0f} min of pacing"
    )
    if not pre.ok:
        for problem in pre.problems:
            print(f"  problem: {problem}")
        print("the projection does not fit the milestone budget; nothing was sent")
        return 1
    if args.dry_run:
        print("dry run: nothing was sent")
        return 0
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

    run_key = f"test_{args.prompt_version}"
    directory = ROOT / "runs" / "cassettes" / run_key / model_key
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
    scores: list[CaseScore] = []
    telemetry: list[RunTelemetry] = []
    category_of: dict[str, str] = {}
    calibration_ids: set[str] = set()
    errors_seen: list[Json] = []
    consecutive_errors = 0
    stopped_early = False
    for position, case in enumerate(test_cases, 1):
        category_of[case.id] = case.category
        if case.calibration:
            calibration_ids.add(case.id)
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
                audit_path=None
                if case.calibration
                else ROOT / "runs" / "audit" / run_key / f"{case.id}.jsonl",
                limits=replace(LIMITS, prompt_version=args.prompt_version),
            )
        except Exception as exc:
            consecutive_errors += 1
            message = spike.scrub(f"{type(exc).__name__}: {exc}", secrets)
            label = "calibration case" if case.calibration else case.id
            print(f"  [{position}/{len(test_cases)}] {label} ERROR: {message}")
            errors_seen.append({"id": None if case.calibration else case.id, "error": message})
            if consecutive_errors >= 2:
                print("two consecutive errors: stopping to protect the quota")
                stopped_early = True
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
        if case.calibration:
            print(f"  [{position}/{len(test_cases)}] calibration case done (details withheld)")
            continue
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
                "escalation": score.escalation,
                "forbidden_call_used": score.forbidden_call_used,
            }
        )
        print(
            f"  [{position}/{len(test_cases)}] {case.id} [{case.category}] expected={case.expected_outcome} "
            f"got={run.record.outcome} steps={run.result.steps} match={score.outcome_match} "
            f"det_success={score.task_success_det} wrong_action={list(score.wrong_action_reasons)}"
        )

    completed = len(scores)
    output: Json = {
        "date": today_utc(),
        "provider": args.provider,
        "model": args.model,
        **commit_state(),
        "fingerprint": fingerprint(args.prompt_version),
        "prompt_version": args.prompt_version,
        "framework": {
            name: metadata.version(name)
            for name in ("agent-framework-core", "agent-framework-openai", "openai")
        },
        "split": {
            "seed": lock["seed"],
            "locked": True,
            "test_ratio": lock["test_ratio"],
            "cases_sha256": lock["cases_sha256"],
            "rulings_sha256": rulings_sha,
        },
        "test_cases": len(test_cases),
        "calibration_cases": calibration_count,
        "cases_completed": completed,
        "complete": completed == len(test_cases) and not stopped_early,
        "live_requests_this_run": transport.live_calls,
        "errors": errors_seen,
        "rows": rows,
    }
    if completed:
        non_calibration = [s for s in scores if s.case_id not in calibration_ids]
        calibration = [s for s in scores if s.case_id in calibration_ids]
        telemetry_summary = summarize_telemetry(telemetry, scores)
        output["summary"] = summarize(scores)
        output["intervals"] = {
            "task_success_det": interval([1.0 if s.task_success_det else 0.0 for s in scores]),
            "outcome_match": interval([1.0 if s.outcome_match else 0.0 for s in scores]),
            "wrong_action": interval([1.0 if s.wrong_action else 0.0 for s in scores]),
        }
        by_category: dict[str, Counter[str]] = {}
        for s in non_calibration:
            tally = by_category.setdefault(category_of[s.case_id], Counter())
            tally["n"] += 1
            tally["outcome_match"] += int(s.outcome_match)
            tally["task_success_det"] += int(s.task_success_det)
            tally["wrong_action"] += int(s.wrong_action)
        output["by_category_non_calibration"] = {k: dict(v) for k, v in sorted(by_category.items())}
        output["calibration_aggregate"] = {
            "cases": len(calibration),
            "outcome_match": sum(int(s.outcome_match) for s in calibration),
            "task_success_det": sum(int(s.task_success_det) for s in calibration),
            "wrong_action_cases": sum(int(s.wrong_action) for s in calibration),
        }
        output["telemetry"] = {
            "resolve_rate": telemetry_summary.resolve_rate,
            "escalation_rate": telemetry_summary.escalation_rate,
            "unfinished_rate": telemetry_summary.unfinished_rate,
            "wrong_action_rate": telemetry_summary.wrong_action_rate,
            "live_runs": telemetry_summary.live_runs,
            "latency_p50_seconds": telemetry_summary.latency_p50_seconds,
            "latency_p95_seconds": telemetry_summary.latency_p95_seconds,
            "requests": telemetry_summary.requests,
            "input_tokens": telemetry_summary.input_tokens,
            "output_tokens": telemetry_summary.output_tokens,
            "cost_usd": telemetry_summary.cost_usd,
        }
        print("summary:", json.dumps(output["summary"]))
        print("intervals:", json.dumps(output["intervals"]))
        print("telemetry:", json.dumps(output["telemetry"]))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(output, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    peak = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    print(
        f"{completed}/{len(test_cases)} cases; {transport.live_calls} live requests, "
        f"{transport.hits} replayed; peak memory {peak} MiB; results in {out.relative_to(ROOT)}"
    )
    return 0 if output["complete"] else 3


def main() -> int:
    parser = argparse.ArgumentParser(
        description="One run of the framework agent on the locked test split (ADR-0046)"
    )
    parser.add_argument("--confirm-spend", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--provider", choices=["gemini", "groq"], default="gemini")
    parser.add_argument("--model", default="gemini-3.5-flash-lite")
    parser.add_argument("--max-requests", type=int, default=300)
    parser.add_argument("--prompt-version", choices=["v1", "v2"], required=True)
    parser.add_argument("--resume-partial", action="store_true")
    args = parser.parse_args()
    if not args.confirm_spend and not args.dry_run:
        print("refusing to spend free-tier quota without --confirm-spend")
        return 2
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    sys.exit(main())
