"""Gemini thought-signature diagnosis through Agent Framework (ADR-0010).

Run (spends about 6 free-tier requests; needs --confirm-spend):
  PYTHONPATH=src uv run --group framework python tools/spike_gemini.py diagnose --confirm-spend
Run (local files only, no network): record the earlier spike's untracked Gemini requests:
  PYTHONPATH=src uv run python tools/spike_gemini.py reconcile
Keys are read from ~/.config/northwind/.env and are never printed. The capture prints request
shapes and scrubbed error text only: never a signature value, a message body or a key.
"""

import argparse
import asyncio
import importlib
import json
import resource
import sys
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from northwind_agent.budget import load_config
from northwind_agent.evals.quota import QuotaTracker, today_utc
from northwind_agent.keys import DEFAULT_PATH, check_env_file, load_env
from northwind_agent.providers import spike
from northwind_agent.providers.gemini_signatures import (
    gemini_message_preparer,
    gemini_response_parser,
)

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://generativelanguage.googleapis.com/v1beta/openai/"
RESULTS = ROOT / "runs" / "spike_results.json"
FRAMEWORK_REQUESTS_PER_RUN = 3
INSTRUCTIONS = (
    "You are a service desk assistant. Always use the lookup_user tool to answer "
    "questions about people. Answer in one short sentence and end with the word DONE."
)
Json = dict[str, Any]


def make_lookup_tool(calls: list[str]) -> Callable[[str], str]:
    def lookup_user(user: str) -> str:
        """Look up a person by UPN or short name and return their title and manager."""
        calls.append(user)
        return json.dumps(spike.TOOL_RESULT)

    return lookup_user


def summarize_request(body: Json) -> Json:
    messages: list[Json] = []
    for message in body.get("messages") or []:
        calls = message.get("tool_calls") or []
        messages.append(
            {
                "role": message.get("role"),
                "tool_calls": len(calls),
                "with_extra_content": sum(
                    1 for call in calls if isinstance(call, dict) and "extra_content" in call
                ),
            }
        )
    tools = body.get("tools") or []
    functions = [t.get("function", {}) for t in tools if isinstance(t, dict)]
    return {
        "top_level_keys": sorted(body),
        "messages": messages,
        "tools": len(tools),
        "function_keys": sorted({key for f in functions for key in f}),
        "schema_keys": sorted({key for f in functions for key in (f.get("parameters") or {})}),
    }


class Capture:
    def __init__(self, secrets: list[str]) -> None:
        self.secrets = secrets
        self.exchanges: list[Json] = []

    async def on_request(self, request: httpx.Request) -> None:
        try:
            body = json.loads(request.content) if request.content else {}
        except ValueError:
            body = {}
        self.exchanges.append(
            {"request": summarize_request(body if isinstance(body, dict) else {})}
        )

    async def on_response(self, response: httpx.Response) -> None:
        await response.aread()
        entry = self.exchanges[-1]
        entry["status"] = response.status_code
        entry["error"] = (
            None if response.status_code == 200 else spike.scrub(response.text, self.secrets)
        )


def load_client_class() -> Any:
    for module_name in ("agent_framework_openai", "agent_framework.openai"):
        try:
            module = importlib.import_module(module_name)
        except ImportError:
            continue
        found = getattr(module, "OpenAIChatCompletionClient", None)
        if found is not None:
            return found
    raise SystemExit("OpenAIChatCompletionClient not found; run with --group framework")


def make_agent(client: Any, tools: list[Any]) -> Any:
    as_agent = getattr(client, "as_agent", None)
    if as_agent is not None:
        return as_agent(instructions=INSTRUCTIONS, tools=tools)
    core = importlib.import_module("agent_framework")
    return core.Agent(client=client, instructions=INSTRUCTIONS, tools=tools)


async def run_variant(
    label: str, client_class: Any, key: str, model: str, hooks: Json, secrets: list[str]
) -> Json:
    openai = importlib.import_module("openai")
    capture = Capture(secrets)
    http_client = httpx.AsyncClient(
        timeout=90.0,
        event_hooks={"request": [capture.on_request], "response": [capture.on_response]},
    )
    sdk = openai.AsyncOpenAI(api_key=key, base_url=BASE, http_client=http_client)
    calls: list[str] = []
    outcome: Json = {"variant": label}
    try:
        client = client_class(model=model, async_client=sdk, **hooks)
        agent = make_agent(client, [make_lookup_tool(calls)])
        result = await agent.run("Who is the line manager of tom.hargreaves?")
        text = str(getattr(result, "text", None) or result)
        outcome.update({"error": None, "reply": text[:100], "tool_calls": len(calls)})
    except Exception as exc:
        message = spike.scrub(f"{type(exc).__name__}: {exc}", secrets)
        outcome.update({"error": message, "reply": None, "tool_calls": len(calls)})
    finally:
        await http_client.aclose()
    outcome["exchanges"] = capture.exchanges
    return outcome


def describe(outcome: Json) -> None:
    print(f"== variant: {outcome['variant']} ==")
    print(f"  tool called {outcome['tool_calls']} time(s); reply: {outcome['reply']!r}")
    if outcome["error"]:
        print(f"  raised: {outcome['error']}")
    for index, exchange in enumerate(outcome["exchanges"], 1):
        request = exchange["request"]
        shape = ", ".join(
            f"{m['role']}(calls={m['tool_calls']}, extra_content={m['with_extra_content']})"
            if m["tool_calls"]
            else str(m["role"])
            for m in request["messages"]
        )
        print(f"  request {index}: {shape}")
        print(
            f"    keys={request['top_level_keys']} tools={request['tools']} "
            f"function_keys={request['function_keys']} schema_keys={request['schema_keys']}"
        )
        status = exchange.get("status")
        print(f"    -> HTTP {status}" + (f": {exchange['error']}" if exchange.get("error") else ""))


async def diagnose(args: argparse.Namespace) -> int:
    report = check_env_file(DEFAULT_PATH, repo_root=ROOT)
    keys = load_env(DEFAULT_PATH)
    if not report.ok or not keys.get("GEMINI_API_KEY"):
        print("keys file problem; run tools/check_keys.py")
        return 1
    key = keys["GEMINI_API_KEY"]
    secrets = [value for value in keys.values() if value]
    limits = load_config(ROOT / "config" / "provider_limits.json")
    names = [m for (p, m) in limits.models if p == "gemini"]
    config_name = spike.resolve_config_name(names, args.model)
    tracker = QuotaTracker(ROOT / ".quota" / "usage.json", limits)
    client_class = load_client_class()
    variants: list[tuple[str, Json]] = [
        ("default", {}),
        (
            "with_signature_hooks",
            {
                "response_parser": gemini_response_parser,
                "message_preparer": gemini_message_preparer,
            },
        ),
    ]
    outcomes: list[Json] = []
    sent = 0
    for label, hooks in variants:
        if sent >= args.max_requests:
            print("request cap reached; stopping")
            break
        outcome = await run_variant(label, client_class, key, args.model, hooks, secrets)
        sent += len(outcome["exchanges"])
        if config_name is not None:
            tracker.record(
                "gemini", config_name, today_utc(), requests=len(outcome["exchanges"]), tokens=0
            )
        describe(outcome)
        outcomes.append(outcome)
        await asyncio.sleep(5)
    previous: Json = json.loads(RESULTS.read_text(encoding="utf-8")) if RESULTS.exists() else {}
    previous["gemini_diagnose"] = {"date": today_utc(), "model": args.model, "outcomes": outcomes}
    RESULTS.write_text(json.dumps(previous, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    peak = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    print(f"{sent} requests sent; quota tracked under: {config_name}; peak memory {peak} MiB")
    return 0


def reconcile() -> int:
    marker = ROOT / ".quota" / "spike_reconciled.json"
    if marker.exists():
        print("already reconciled; nothing changed")
        return 0
    data: Json = json.loads(RESULTS.read_text(encoding="utf-8"))
    limits = load_config(ROOT / "config" / "provider_limits.json")
    names = [m for (p, m) in limits.models if p == "gemini"]
    tracker = QuotaTracker(ROOT / ".quota" / "usage.json", limits)
    recorded: dict[str, int] = {}
    for stage in ("probe", "framework"):
        entry = data.get(stage)
        if not entry:
            continue
        counts: Counter[str] = Counter()
        rows = [r for r in entry["results"] if r["provider"] == "gemini"]
        if stage == "probe":
            for row in rows:
                if not str(row["detail"]).startswith("skipped"):
                    counts[row["model"]] += 1
        else:
            for model in {row["model"] for row in rows}:
                counts[model] += FRAMEWORK_REQUESTS_PER_RUN
        for model, count in counts.items():
            name = spike.resolve_config_name(names, model)
            if name is None:
                print(f"no config name for {model}; not recorded")
                continue
            tracker.record("gemini", name, entry["date"], requests=count, tokens=0)
            recorded[f"{stage}:{name}"] = count
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps(recorded, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("recorded (tokens unknown, framework runs counted at 3 requests each):")
    for name, count in sorted(recorded.items()):
        print(f"  {name}: {count}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Gemini thought-signature diagnosis (ADR-0010)")
    parser.add_argument("command", choices=["diagnose", "reconcile"])
    parser.add_argument("--confirm-spend", action="store_true")
    parser.add_argument("--model", default="gemini-3.5-flash-lite")
    parser.add_argument("--max-requests", type=int, default=12)
    args = parser.parse_args()
    if args.command == "reconcile":
        return reconcile()
    if not args.confirm_spend:
        print("refusing to spend free-tier quota without --confirm-spend")
        return 2
    return asyncio.run(diagnose(args))


if __name__ == "__main__":
    sys.exit(main())
