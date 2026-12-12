"""Pre-flight projection for a DEV baseline from measured per-case averages.

Run: PYTHONPATH=src uv run python tools/baseline_preflight.py --cases 56
Offline and free. Uses pilot files (runs/pilot_*.json) when they exist, otherwise the single
live check (runs/framework_live_check.json, n=1 per model). Every projection is a planning
figure, not a prediction; runs that failed are skipped.
"""

import argparse
import json
from pathlib import Path

from northwind_agent.budget import load_config
from northwind_agent.evals.quota import QuotaTracker, today_utc
from northwind_agent.providers import spike

ROOT = Path(__file__).resolve().parent.parent


def measurements() -> list[tuple[str, str, str, float, float, int]]:
    """(provider, model, source, requests per case, tokens per case, number of cases)."""
    found: list[tuple[str, str, str, float, float, int]] = []
    for path in sorted((ROOT / "runs").glob("pilot_*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("cases_completed", 0) > 0:
            averages = data["averages"]
            found.append(
                (
                    data["provider"],
                    data["model"],
                    f"pilot ({data['date']})",
                    float(averages["requests_per_case"]),
                    float(averages["tokens_per_case"]),
                    int(data["cases_completed"]),
                )
            )
    if found:
        return found
    live = ROOT / "runs" / "framework_live_check.json"
    if live.exists():
        for run in json.loads(live.read_text(encoding="utf-8"))["runs"]:
            if run["error"]:
                print(f"{run['provider']} / {run['model']}: no measurement (the run failed)")
                continue
            found.append(
                (
                    run["provider"],
                    run["model"],
                    "live check",
                    float(run["steps"]),
                    float(sum(run["tokens"])),
                    1,
                )
            )
    return found


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", type=int, default=56)
    args = parser.parse_args()
    limits = load_config(ROOT / "config" / "provider_limits.json")
    tracker = QuotaTracker(ROOT / ".quota" / "usage.json", limits)
    rows = measurements()
    if not rows:
        print("no measurements found; run the live check or the pilot first")
        return
    for provider, model, source, requests, tokens, count in rows:
        names = [m for (p, m) in limits.models if p == provider]
        name = spike.resolve_config_name(names, model)
        if name is None:
            print(f"{provider} / {model}: not in the quota config")
            continue
        print(
            f"{provider} / {model}: {requests:.1f} requests and {int(tokens)} tokens per case "
            f"({source}, n={count})"
        )
        for milestone in (False, True):
            result = tracker.preflight(
                provider,
                name,
                today_utc(),
                planned_cases=args.cases,
                avg_requests_per_case=requests,
                avg_tokens_per_case=tokens,
                milestone=milestone,
            )
            kind = "milestone" if milestone else "routine"
            token_budget = (
                "no daily token limit"
                if result.run_token_budget is None
                else result.run_token_budget
            )
            print(
                f"  {kind}: {'fits' if result.ok else 'DOES NOT FIT'} for {args.cases} cases; "
                f"projected {result.projected_requests} requests and {result.projected_tokens} "
                f"tokens; run budget {result.run_request_budget} requests, tokens: {token_budget}; "
                f"left today {result.daily_requests_left} requests; minimum pacing "
                f"{result.min_seconds_between_requests:.1f} s per request "
                f"({result.minimum_wall_seconds / 60:.0f} min of waiting)"
            )
            for problem in result.problems:
                print(f"    problem: {problem}")


if __name__ == "__main__":
    main()
