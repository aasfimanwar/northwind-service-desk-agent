"""Provider spike (ADR-0010): model ids, system instructions, tool calling and the framework.

Stages (keys are read from ~/.config/northwind/.env and are never printed):
  discover   lists model ids only; spends no generation quota
  probe      raw HTTP probes per model; spends free-tier quota; needs --confirm-spend
  framework  one Agent Framework run per model; spends free-tier quota; needs --confirm-spend

Run: PYTHONPATH=src uv run --group framework python tools/spike_providers.py discover
Results of probe and framework are written to runs/spike_results.json (gitignored).
"""

import argparse
import asyncio
import importlib
import json
import resource
import sys
import time
from collections.abc import Callable
from importlib import metadata
from pathlib import Path
from typing import Any

import httpx

from northwind_agent.budget import LimitsConfig, load_config
from northwind_agent.evals.quota import QuotaTracker, today_utc
from northwind_agent.keys import DEFAULT_PATH, check_env_file, load_env
from northwind_agent.providers import spike

ROOT = Path(__file__).resolve().parent.parent
BASES = {
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "groq": "https://api.groq.com/openai/v1",
}
GEMINI_NATIVE_MODELS = "https://generativelanguage.googleapis.com/v1beta/models"
PACE_SECONDS = {"gemini": 5.0, "groq": 20.0}
MAX_TOKENS = {"gemini": 1024, "groq": 1500}
FRAMEWORK_REQUESTS_PER_RUN = 3
Json = dict[str, Any]


def make_lookup_tool(calls: list[str]) -> Callable[[str], str]:
    def lookup_user(user: str) -> str:
        """Look up a person by UPN or short name and return their title and manager."""
        calls.append(user)
        return json.dumps(spike.TOOL_RESULT)

    return lookup_user


class Session:
    def __init__(self, keys: dict[str, str], limits: LimitsConfig, max_requests: int) -> None:
        self.keys = {"gemini": keys.get("GEMINI_API_KEY", ""), "groq": keys.get("GROQ_API_KEY", "")}
        self.secrets = [value for value in keys.values() if value]
        self.http = httpx.Client(timeout=90.0)
        self.tracker = QuotaTracker(ROOT / ".quota" / "usage.json", limits)
        self.limits = limits
        self.max_requests = max_requests
        self.requests = 0
        self.untracked = 0
        self.results: list[Json] = []
        self._last: dict[str, float] = {}

    # ---- plumbing --------------------------------------------------------------------
    def _headers(self, provider: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.keys[provider]}"}

    def _json(self, response: httpx.Response) -> Json:
        try:
            body = response.json()
        except ValueError:
            return {"raw": spike.scrub(response.text, self.secrets)}
        return body if isinstance(body, dict) else {"raw": spike.scrub(str(body), self.secrets)}

    def pace(self, provider: str) -> None:
        wait = PACE_SECONDS[provider] - (time.monotonic() - self._last.get(provider, -1e9))
        if wait > 0:
            time.sleep(wait)
        self._last[provider] = time.monotonic()

    def _track(self, provider: str, model: str, requests: int, tokens: int) -> None:
        try:
            self.tracker.record(provider, model, today_utc(), requests=requests, tokens=tokens)
        except KeyError:
            self.untracked += requests

    def list_models(self, provider: str) -> list[str]:
        ids: list[str] = []
        response = self.http.get(f"{BASES[provider]}/models", headers=self._headers(provider))
        if response.status_code == 200:
            ids = spike.model_ids(self._json(response))
        else:
            detail = spike.scrub(response.text, self.secrets)
            print(f"  {provider}: model listing returned {response.status_code}: {detail}")
        if provider == "gemini" and not ids:
            token: str | None = None
            for _ in range(5):
                params = {"pageSize": "200"}
                if token:
                    params["pageToken"] = token
                native = self.http.get(
                    GEMINI_NATIVE_MODELS,
                    headers={"x-goog-api-key": self.keys["gemini"]},
                    params=params,
                )
                if native.status_code != 200:
                    print(f"  gemini native listing returned {native.status_code}")
                    break
                body = self._json(native)
                ids += spike.model_ids(body)
                token = body.get("nextPageToken")
                if not token:
                    break
        return sorted(set(ids))

    def chat(self, provider: str, model: str, payload: Json) -> tuple[int, Json, float]:
        for attempt in range(2):
            if self.requests >= self.max_requests:
                raise SystemExit("request cap reached; nothing more was sent")
            self.pace(provider)
            started = time.perf_counter()
            response = self.http.post(
                f"{BASES[provider]}/chat/completions",
                headers=self._headers(provider),
                json=payload,
            )
            seconds = time.perf_counter() - started
            self.requests += 1
            body = self._json(response)
            usage = body.get("usage")
            tokens = int(usage.get("total_tokens", 0)) if isinstance(usage, dict) else 0
            self._track(provider, model, 1, tokens)
            if response.status_code == 429 and attempt == 0:
                try:
                    wait = min(float(response.headers.get("retry-after", "30")), 60.0)
                except ValueError:
                    wait = 30.0
                time.sleep(wait)
                continue
            return response.status_code, body, seconds
        raise RuntimeError("unreachable")

    def note(
        self,
        provider: str,
        model: str,
        probe: str,
        passed: bool,
        detail: str,
        status: int | None = None,
        seconds: float | None = None,
    ) -> None:
        self.results.append(
            {
                "provider": provider,
                "model": model,
                "probe": probe,
                "passed": passed,
                "detail": spike.scrub(detail, self.secrets),
                "http_status": status,
                "seconds": None if seconds is None else round(seconds, 2),
            }
        )
        flag = "PASS" if passed else "FAIL"
        print(f"  [{flag}] {provider} {model} {probe}: {self.results[-1]['detail']}")


def base_payload(provider: str, model: str, messages: list[Json], **extra: Any) -> Json:
    return {
        "model": model,
        "messages": messages,
        "temperature": 0,
        "max_tokens": MAX_TOKENS[provider],
        **extra,
    }


def run_probes(session: Session, provider: str, model: str) -> None:
    def attempt(
        probe: str, payload: Json, check: Callable[[Json], tuple[bool, str]]
    ) -> tuple[bool, Json]:
        status, body, seconds = session.chat(provider, model, payload)
        if status != 200:
            error = spike.scrub(json.dumps(body), session.secrets)
            session.note(provider, model, probe, False, f"HTTP {status}: {error}", status, seconds)
            return False, body
        passed, detail = check(body)
        session.note(provider, model, probe, passed, detail, status, seconds)
        return passed, body

    system_messages: list[Json] = [
        {"role": "system", "content": f"Reply with exactly the single word {spike.SYSTEM_WORD}."},
        {"role": "user", "content": "Hello"},
    ]
    attempt(
        "system_instruction", base_payload(provider, model, system_messages), spike.check_system
    )

    tool_messages: list[Json] = [
        {
            "role": "system",
            "content": "You are a service desk assistant. Use tools to look people up.",
        },
        {"role": "user", "content": "Who is the line manager of tom.hargreaves? Look him up."},
    ]
    tool_payload = base_payload(
        provider, model, tool_messages, tools=[spike.LOOKUP_TOOL], tool_choice="auto"
    )
    called, body = attempt("tool_call", tool_payload, spike.check_tool_call)
    message = spike.first_message(body) if called else None
    if message is None:
        session.note(provider, model, "tool_loop", False, "skipped: no tool call to continue")
    else:
        for probe, keep in (("tool_loop", True), ("tool_loop_without_extra_content", False)):
            if not keep and not spike.has_extra_content(message):
                session.note(provider, model, probe, True, "skipped: no extra_content returned")
                continue
            followup = spike.build_followup(message, keep_extra=keep)
            payload = base_payload(
                provider, model, [*tool_messages, *followup], tools=[spike.LOOKUP_TOOL]
            )
            attempt(probe, payload, spike.check_followup)

    structured_messages: list[Json] = [
        {"role": "system", "content": "Classify the ticket. Reply with JSON only."},
        {"role": "user", "content": "Ticket: I forgot my password. Is it resolve or escalate?"},
    ]
    structured = base_payload(
        provider, model, structured_messages, response_format=spike.STRUCTURED_FORMAT
    )
    attempt("structured_output", structured, spike.check_structured)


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


def make_agent(client: Any, instructions: str, tools: list[Any]) -> Any:
    as_agent = getattr(client, "as_agent", None)
    if as_agent is not None:
        return as_agent(instructions=instructions, tools=tools)
    core = importlib.import_module("agent_framework")
    return core.Agent(client=client, instructions=instructions, tools=tools)


async def run_framework(session: Session, targets: list[tuple[str, str]]) -> None:
    client_class = load_client_class()
    instructions = (
        "You are a service desk assistant. Always use the lookup_user tool to answer "
        "questions about people. Answer in one short sentence and end with the word DONE."
    )
    for provider, model in targets:
        calls: list[str] = []
        try:
            session.pace(provider)
            base = BASES[provider] + "/"
            try:
                client = client_class(model=model, base_url=base, api_key=session.keys[provider])
            except TypeError:
                client = client_class(model_id=model, base_url=base, api_key=session.keys[provider])
            agent = make_agent(client, instructions, [make_lookup_tool(calls)])
            started = time.perf_counter()
            result = await agent.run("Who is the line manager of tom.hargreaves?")
            seconds = time.perf_counter() - started
            text = str(getattr(result, "text", None) or result)
            session.requests += FRAMEWORK_REQUESTS_PER_RUN
            session._track(provider, model, FRAMEWORK_REQUESTS_PER_RUN, 0)
            session.note(
                provider,
                model,
                "framework_tool_call",
                bool(calls),
                f"tool called {len(calls)} time(s)",
                None,
                seconds,
            )
            answered = "sarah" in text.casefold()
            session.note(
                provider,
                model,
                "framework_answer_uses_tool_result",
                answered,
                f"reply: {text[:80]!r}",
            )
            session.note(
                provider,
                model,
                "framework_system_instruction",
                "done" in text.casefold(),
                "reply ends with DONE" if "done" in text.casefold() else "DONE missing",
            )
        except Exception as exc:
            session.requests += FRAMEWORK_REQUESTS_PER_RUN
            session._track(provider, model, FRAMEWORK_REQUESTS_PER_RUN, 0)
            session.note(
                provider, model, "framework_tool_call", False, f"{type(exc).__name__}: {exc}"
            )


def versions() -> dict[str, str]:
    found: dict[str, str] = {}
    for name in ("agent-framework-core", "agent-framework-openai", "openai", "httpx"):
        try:
            found[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            found[name] = "not installed"
    return found


def choose(ids: dict[str, list[str]], args: argparse.Namespace) -> dict[str, str | None]:
    return {
        "gemini_eval": args.gemini_eval or spike.pick_model(ids["gemini"], ("3.5", "flash-lite")),
        "gemini_dev": args.gemini_dev or spike.pick_model(ids["gemini"], ("3.1", "flash-lite")),
        "groq_judge": args.groq_judge or spike.pick_model(ids["groq"], ("qwen", "27b")),
        "groq_alt": args.groq_alt or spike.pick_model(ids["groq"], ("gpt-oss-120b",)),
    }


def peak_mib() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)


def main() -> int:
    parser = argparse.ArgumentParser(description="Provider spike (ADR-0010)")
    parser.add_argument("command", choices=["discover", "probe", "framework"])
    parser.add_argument("--confirm-spend", action="store_true")
    parser.add_argument("--max-requests", type=int, default=40)
    parser.add_argument("--gemini-eval")
    parser.add_argument("--gemini-dev")
    parser.add_argument("--groq-judge")
    parser.add_argument("--groq-alt")
    args = parser.parse_args()

    if args.command != "discover" and not args.confirm_spend:
        print("refusing to spend free-tier quota without --confirm-spend")
        return 2
    report = check_env_file(DEFAULT_PATH, repo_root=ROOT)
    if not report.ok:
        print("keys file problem; run tools/check_keys.py")
        return 1
    keys = load_env(DEFAULT_PATH)
    if not (keys.get("GEMINI_API_KEY") and keys.get("GROQ_API_KEY")):
        print("a model key is missing; run tools/check_keys.py")
        return 1
    limits = load_config(ROOT / "config" / "provider_limits.json")
    session = Session(keys, limits, args.max_requests)

    ids = {provider: session.list_models(provider) for provider in ("gemini", "groq")}
    picks = choose(ids, args)

    if args.command == "discover":
        print("Framework packages:", json.dumps(versions()))
        print("Models in config/provider_limits.json (the names used for quota tracking):")
        for provider, model in sorted(limits.models):
            print(f"  {provider}: {model}")
        for provider in ("gemini", "groq"):
            shown = (
                ids[provider] if provider == "groq" else [i for i in ids[provider] if "gemini" in i]
            )
            print(f"API model ids, {provider} ({len(ids[provider])} total, showing {len(shown)}):")
            for model_id in shown:
                print(f"  {model_id}")
        print("Selected for the probes (override with --gemini-eval and similar flags):")
        for role, chosen in picks.items():
            tracked = any(chosen == m for (_, m) in limits.models) if chosen else False
            print(f"  {role}: {chosen}  (in config: {tracked})")
        print(f"requests made: {len(ids)} listing calls; peak memory {peak_mib()} MiB")
        return 0

    plan = {role: model for role, model in picks.items() if model}
    print("Plan:", json.dumps(plan), "| request cap:", args.max_requests)
    if args.command == "probe":
        for role, model in plan.items():
            run_probes(session, "gemini" if role.startswith("gemini") else "groq", model)
    else:
        targets = [
            ("gemini", plan["gemini_eval"]) if "gemini_eval" in plan else None,
            ("groq", plan["groq_judge"]) if "groq_judge" in plan else None,
            ("groq", plan["groq_alt"]) if "groq_alt" in plan else None,
        ]
        asyncio.run(run_framework(session, [t for t in targets if t is not None]))

    out = ROOT / "runs" / "spike_results.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    previous: Json = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    previous[args.command] = {
        "date": today_utc(),
        "framework": versions(),
        "plan": plan,
        "results": session.results,
        "requests_sent": session.requests,
        "requests_not_in_quota_config": session.untracked,
    }
    out.write_text(json.dumps(previous, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    passed = sum(1 for r in session.results if r["passed"])
    print(f"{passed}/{len(session.results)} checks passed; {session.requests} requests sent")
    print(f"requests not tracked (model id not in config): {session.untracked}")
    print(f"peak memory {peak_mib()} MiB; results in {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
