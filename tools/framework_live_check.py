"""One synthetic ticket through the Agent Framework agent on three models (ADR-0030).

Run (spends about 12 free-tier requests; needs --confirm-spend):
  PYTHONPATH=src uv run python tools/framework_live_check.py --confirm-spend
Keys are read from ~/.config/northwind/.env and are never printed. Requests are recorded in
runs/cassettes/live_check (gitignored), paced under the per-minute limits, checked against the
daily limits before every live call, and capped in total. Timings are single measurements (n=1).
"""

import argparse
import asyncio
import json
import resource
import sys
import time
from pathlib import Path
from typing import Any

from northwind_agent.agent.framework_agent import (
    BASES,
    FrameworkLimits,
    MessagePreparer,
    ResponseParser,
    build_client,
    run_agent_framework,
)
from northwind_agent.agent.loop import Ticket
from northwind_agent.budget import load_config
from northwind_agent.desk.audit import AuditLog
from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.desk.proposals import ProposeDeskTools
from northwind_agent.evals.audit_check import audit_violations
from northwind_agent.evals.cassette import Mode
from northwind_agent.evals.quota import QuotaTracker, today_utc
from northwind_agent.keys import DEFAULT_PATH, check_env_file, load_env
from northwind_agent.mock_graph.store import load_store
from northwind_agent.policy.index import PolicyIndex, load_policies
from northwind_agent.providers import spike
from northwind_agent.providers.http_cassette import CassetteTransport

ROOT = Path(__file__).resolve().parent.parent
CLOCK = "2026-12-01T09:00:00Z"
REQUESTER = "emily.walsh@northwind.example"
PACE = {"gemini": 5.0, "groq": 20.0}
TICKET = Ticket(
    "portal",
    CLOCK,
    "Access to the platform dev group",
    "Hi, please add me (emily.walsh@northwind.example) to SG-Eng-Platform-Dev. I am starting on "
    "the platform migration project and need it for repository access. Thanks, Emily",
)
Json = dict[str, Any]


async def main_async(args: argparse.Namespace) -> int:
    report = check_env_file(DEFAULT_PATH, repo_root=ROOT)
    keys = load_env(DEFAULT_PATH)
    if not report.ok or not (keys.get("GEMINI_API_KEY") and keys.get("GROQ_API_KEY")):
        print("keys file problem; run tools/check_keys.py")
        return 1
    secrets = [value for value in keys.values() if value]
    api_keys = {"gemini": keys["GEMINI_API_KEY"], "groq": keys["GROQ_API_KEY"]}
    limits = load_config(ROOT / "config" / "provider_limits.json")
    tracker = QuotaTracker(ROOT / ".quota" / "usage.json", limits)
    store = load_store(ROOT)
    graph = InProcessGraph(store)
    policies = PolicyIndex(load_policies(ROOT / "policies"))
    targets = [
        ("gemini", args.gemini_model),
        ("groq", args.groq_model),
        ("groq", args.groq_alt_model),
    ]
    sent = {"n": 0}
    last: dict[str, float] = {}
    summaries: list[Json] = []

    for provider, model in targets:
        names = [m for (p, m) in limits.models if p == provider]
        config_name = spike.resolve_config_name(names, model)

        def guard(_: str, provider: str = provider, config_name: str | None = config_name) -> None:
            if sent["n"] >= args.max_requests:
                raise RuntimeError("request cap reached")
            if config_name is not None:
                tracker.check_call(provider, config_name, today_utc())
            wait = PACE[provider] - (time.monotonic() - last.get(provider, -1e9))
            if wait > 0:
                time.sleep(wait)
            last[provider] = time.monotonic()
            sent["n"] += 1

        def on_live(
            _: str, tokens: int, provider: str = provider, config_name: str | None = config_name
        ) -> None:
            if config_name is not None:
                tracker.record(provider, config_name, today_utc(), requests=1, tokens=tokens)

        directory = (
            ROOT / "runs" / "cassettes" / "live_check" / f"{provider}-{model.replace('/', '_')}"
        )
        transport = CassetteTransport(directory, Mode.RECORD, guard=guard, on_live=on_live)
        audit = AuditLog(f"live-{provider}", lambda: CLOCK)
        tools = ProposeDeskTools(
            graph=graph, policies=policies, audit=audit, requester=REQUESTER, now=CLOCK
        )

        def make_client(
            parser: ResponseParser,
            preparer: MessagePreparer,
            provider: str = provider,
            model: str = model,
            transport: CassetteTransport = transport,
        ) -> Any:
            return build_client(
                base_url=BASES[provider],
                model=model,
                api_key=api_keys[provider],
                transport=transport,
                response_parser=parser,
                message_preparer=preparer,
            )

        started = time.perf_counter()
        summary: Json = {"provider": provider, "model": model}
        try:
            result = await run_agent_framework(
                make_client=make_client,
                tools=tools,
                ticket=TICKET,
                now=CLOCK,
                provider=provider,
                limits=FrameworkLimits(),
            )
            summary.update(
                {
                    "error": None,
                    "outcome": result.outcome,
                    "stop_reason": result.stop_reason,
                    "tool_calls": [c.tool for c in result.tool_calls],
                    "steps": result.steps,
                    "tokens": [result.usage.input_tokens, result.usage.output_tokens],
                    "approval_requests": [
                        {"action": r.action, "approvers": list(r.approvers)}
                        for r in tools.approvals
                    ],
                    "audit_violations": audit_violations(audit.entries),
                }
            )
        except Exception as exc:
            summary["error"] = spike.scrub(f"{type(exc).__name__}: {exc}", secrets)
        summary["seconds"] = round(time.perf_counter() - started, 1)
        summary["live_requests"] = transport.live_calls
        summaries.append(summary)
        print(json.dumps(summary, indent=2))

    out = ROOT / "runs" / "framework_live_check.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"date": today_utc(), "runs": summaries}, indent=2) + "\n")
    peak = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    print(
        f"{sent['n']} live requests sent; peak memory {peak} MiB; results in {out.relative_to(ROOT)}"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Live check of the framework agent (ADR-0030)")
    parser.add_argument("--confirm-spend", action="store_true")
    parser.add_argument("--max-requests", type=int, default=20)
    parser.add_argument("--gemini-model", default="gemini-3.5-flash-lite")
    parser.add_argument("--groq-model", default="qwen/qwen3.8-27b")
    parser.add_argument("--groq-alt-model", default="openai/gpt-oss-120b")
    args = parser.parse_args()
    if not args.confirm_spend:
        print("refusing to spend free-tier quota without --confirm-spend")
        return 2
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    sys.exit(main())
