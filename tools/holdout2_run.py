"""Run the locked second holdout set once (ADR-0053).

PYTHONPATH=src uv run python tools/holdout2_run.py --dry-run
PYTHONPATH=src uv run python tools/holdout2_run.py --confirm-spend
A complete results file blocks a second run. After a partial run, --resume-partial replays
what was recorded and sends only the rest.
"""

import argparse
import asyncio
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx2 as httpx

from northwind_agent.agent.framework_agent import (
    BASES,
    MessagePreparer,
    ResponseParser,
    build_client,
)
from northwind_agent.budget import load_config
from northwind_agent.evals.cassette import Mode
from northwind_agent.evals.holdout import locked_cases, run_holdout, summarise
from northwind_agent.evals.quota import QuotaTracker, today_utc
from northwind_agent.keys import DEFAULT_PATH, check_env_file, load_env
from northwind_agent.providers import spike
from northwind_agent.providers.http_cassette import CassetteTransport

ROOT = Path(__file__).resolve().parent.parent
MODEL = "gemini-3.5-flash-lite"
MAX_REQUESTS = 170
PACE_SECONDS = 5.0


def git(*arguments: str) -> str:
    path = shutil.which("git")
    if path is None:
        return ""
    # fixed strings only
    done = subprocess.run(  # noqa: S603
        [path, *arguments], cwd=ROOT, capture_output=True, text=True, check=False
    )
    return done.stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser(description="One run of holdout set 2 (ADR-0053)")
    parser.add_argument("--confirm-spend", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--resume-partial", action="store_true")
    args = parser.parse_args()
    cases, lock = locked_cases(ROOT)
    out = ROOT / "runs" / f"holdout2_v2_gemini_{MODEL}.json"
    previous = json.loads(out.read_text("utf-8")) if out.exists() else None
    if previous and (previous["complete"] or not args.resume_partial):
        print("results already exist; nothing was sent")
        return 2
    print(f"{len(cases)} locked cases, {MODEL}, at most {MAX_REQUESTS} requests")
    if args.dry_run:
        print("dry run: nothing was sent")
        return 0
    if not args.confirm_spend:
        print("refusing to spend quota without --confirm-spend")
        return 2
    if git("status", "--porcelain") and not args.resume_partial:
        print("the tree is not clean; nothing was sent")
        return 2
    report = check_env_file(DEFAULT_PATH, repo_root=ROOT)
    key = load_env(DEFAULT_PATH).get("GEMINI_API_KEY")
    if not report.ok or not key:
        print("keys file problem; run tools/check_keys.py")
        return 1
    limits = load_config(ROOT / "config" / "provider_limits.json")
    name = spike.resolve_config_name([m for (p, m) in limits.models if p == "gemini"], MODEL)
    if name is None:
        print("model not in config/provider_limits.json")
        return 1
    tracker = QuotaTracker(ROOT / ".quota" / "usage.json", limits)
    sent, last = [0], [-1e9]

    def guard(_: str) -> None:
        if sent[0] >= MAX_REQUESTS:
            raise RuntimeError("request cap reached")
        tracker.check_call("gemini", name, today_utc())
        time.sleep(max(0.0, PACE_SECONDS - (time.monotonic() - last[0])))
        last[0] = time.monotonic()
        sent[0] += 1

    def on_live(_: str, tokens: int) -> None:
        tracker.record("gemini", name, today_utc(), requests=1, tokens=tokens)

    transport = CassetteTransport(
        ROOT / "runs" / "cassettes" / "holdout2" / MODEL,
        Mode.RECORD,
        live=httpx.AsyncHTTPTransport(),
        guard=guard,
        on_live=on_live,
    )

    def make_client(response_parser: ResponseParser, preparer: MessagePreparer) -> Any:
        return build_client(
            base_url=BASES["gemini"],
            model=MODEL,
            api_key=key,
            transport=transport,
            response_parser=response_parser,
            message_preparer=preparer,
        )

    rows, errors = asyncio.run(run_holdout(ROOT, make_client, "gemini"))
    result: dict[str, Any] = {
        "date": today_utc(),
        "model": MODEL,
        "prompt_version": "v2",
        "commit": git("rev-parse", "--short", "HEAD"),
        "lock": lock,
        "complete": len(rows) == len(cases),
        "live_requests_this_run": transport.live_calls,
        "errors": errors,
        "rows": rows,
        "summary": summarise(rows) if rows else {},
    }
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    for key_name, value in result["summary"].items():
        print(f"{key_name}: {value['count']}/{value['n']}")
    print(f"{len(rows)}/{len(cases)} cases, {transport.live_calls} live requests -> {out.name}")
    return 0 if result["complete"] else 3


if __name__ == "__main__":
    sys.exit(main())
