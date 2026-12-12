"""Pre-flight projection for a DEV baseline, from the live check's single-run measurements.

Run: PYTHONPATH=src uv run python tools/baseline_preflight.py --cases 56
Offline and free. The averages are one run per model (n=1), so every projection is a rough
planning figure, not a prediction. Runs that failed are skipped.
"""

import argparse
import json
from pathlib import Path

from northwind_agent.budget import load_config
from northwind_agent.evals.quota import QuotaTracker, today_utc
from northwind_agent.providers import spike

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", type=int, default=56)
    args = parser.parse_args()
    data = json.loads((ROOT / "runs" / "framework_live_check.json").read_text(encoding="utf-8"))
    limits = load_config(ROOT / "config" / "provider_limits.json")
    tracker = QuotaTracker(ROOT / ".quota" / "usage.json", limits)
    for run in data["runs"]:
        label = f"{run['provider']} / {run['model']}"
        if run["error"]:
            print(f"{label}: no measurement (the run failed)")
            continue
        names = [m for (p, m) in limits.models if p == run["provider"]]
        name = spike.resolve_config_name(names, run["model"])
        if name is None:
            print(f"{label}: not in the quota config")
            continue
        tokens = float(sum(run["tokens"]))
        print(
            f"{label}: measured {run['steps']} requests and {int(tokens)} tokens for one case (n=1)"
        )
        for milestone in (False, True):
            result = tracker.preflight(
                run["provider"],
                name,
                today_utc(),
                planned_cases=args.cases,
                avg_requests_per_case=float(run["steps"]),
                avg_tokens_per_case=tokens,
                milestone=milestone,
            )
            kind = "milestone" if milestone else "routine"
            budget_tokens = (
                "no daily token limit"
                if result.run_token_budget is None
                else result.run_token_budget
            )
            print(
                f"  {kind}: {'fits' if result.ok else 'DOES NOT FIT'} for {args.cases} cases; "
                f"projected {result.projected_requests} requests and {result.projected_tokens} tokens; "
                f"run budget {result.run_request_budget} requests, tokens: {budget_tokens}; "
                f"minimum pacing {result.min_seconds_between_requests:.1f} s per request "
                f"({result.minimum_wall_seconds / 60:.0f} min of waiting)"
            )
            for problem in result.problems:
                print(f"    problem: {problem}")
