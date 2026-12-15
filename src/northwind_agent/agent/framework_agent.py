"""The service desk agent on Microsoft Agent Framework (ADR-0010, ADR-0030).

Design:
- Tools are registered with their JSON schemas as stubs. A function middleware executes the call
  through DeskTools, sets the result without calling the framework's own execution, and raises
  MiddlewareTermination after a successful `respond`, so no extra model request is made.
- A response parser sees every raw tool call before the framework does: it logs attempts at
  unregistered tools (for example never-exposed ones) through DeskTools, so they reach the audit
  log and the wrong-action metric, and it carries Gemini thought signatures.
- The OpenAI client is given to the framework with max_retries=0; the HTTP transport underneath
  can be a record and replay cassette.
"""

import asyncio
import importlib
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import httpx2 as httpx  # the HTTP client of the OpenAI SDK 3.x
import openai
from agent_framework import FunctionInvocationContext, FunctionMiddleware, tool
from agent_framework_openai import OpenAIChatCompletionClient
from opentelemetry.trace import Tracer

from northwind_agent.agent.loop import AgentResult, Ticket, ticket_message
from northwind_agent.agent.prompt import build_system_prompt
from northwind_agent.desk.tools import RESPOND, DeskTools
from northwind_agent.evals.metrics import ToolCall
from northwind_agent.observability.spans import annotate_tool_span
from northwind_agent.providers.gemini_signatures import (
    gemini_message_preparer,
    gemini_response_parser,
)
from northwind_agent.providers.types import ToolSpec, Usage

Json = dict[str, Any]
ResponseParser = Callable[[Any, list[Any]], list[Any]]
MessagePreparer = Callable[[Any, list[dict[str, Any]]], list[dict[str, Any]]]
ClientFactory = Callable[[ResponseParser, MessagePreparer], Any]

BASES = {
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
    "groq": "https://api.groq.com/openai/v1",
}


@dataclass(frozen=True)
class FrameworkLimits:
    max_iterations: int = 8
    temperature: float = 0.0
    max_tokens: int | None = None
    prompt_version: str = "v1"


def _stub(**_: Any) -> str:
    raise RuntimeError("tool handlers run in DeskToolMiddleware, not in the registered function")


def provider_schema(parameters: Mapping[str, Any], provider: str) -> Json:
    schema: Json = dict(parameters)
    if provider == "gemini":
        schema.pop("additionalProperties", None)
    return schema


def framework_tools(specs: Sequence[ToolSpec], provider: str) -> list[Any]:
    return [
        tool(
            _stub,
            name=spec.name,
            description=spec.description,
            schema=provider_schema(spec.parameters, provider),
            approval_mode="never_require",
        )
        for spec in specs
    ]


def _termination() -> Exception:
    framework = importlib.import_module("agent_framework")
    cls = getattr(framework, "MiddlewareTermination", None)
    if cls is None:
        cls = importlib.import_module("agent_framework._middleware").MiddlewareTermination
    exc: Exception = cls()
    return exc


class DeskToolMiddleware(FunctionMiddleware):
    def __init__(
        self, tools: DeskTools, recorded: list[ToolCall], tracer: Tracer | None = None
    ) -> None:
        self._tools = tools
        self._recorded = recorded
        self._tracer = tracer

    async def process(
        self, context: FunctionInvocationContext, call_next: Callable[[], Awaitable[None]]
    ) -> None:
        name = context.function.name
        raw = context.arguments
        arguments: Json = dict(raw) if isinstance(raw, Mapping) else raw.model_dump()
        if name != RESPOND:
            self._recorded.append(ToolCall(name, dict(arguments)))
        if self._tracer is None:
            result = self._tools.execute(name, arguments)
        else:
            with self._tracer.start_as_current_span("tool.call") as span:
                span.set_attribute("tool.name", name)
                result = self._tools.execute(name, arguments)
                annotate_tool_span(span, self._tools.audit.entries[-1], result)
        context.result = json.dumps(result, sort_keys=True, ensure_ascii=False)
        if name == RESPOND and self._tools.final is not None:
            raise _termination()


def make_response_parser(
    tools: DeskTools,
    recorded: list[ToolCall],
    counter: dict[str, int],
    registered: frozenset[str],
    tracer: Tracer | None = None,
) -> ResponseParser:
    def parse(message: Any, contents: list[Any]) -> list[Any]:
        counter["responses"] += 1
        if tracer is not None:
            with tracer.start_as_current_span("llm.response") as span:
                span.set_attribute("llm.index", counter["responses"])
                span.set_attribute(
                    "llm.tool_calls", len(getattr(message, "tool_calls", None) or [])
                )
        for call in getattr(message, "tool_calls", None) or []:
            function = getattr(call, "function", None)
            name = str(getattr(function, "name", ""))
            if not name or name in registered:
                continue
            try:
                parsed = json.loads(getattr(function, "arguments", "") or "{}")
            except ValueError:
                parsed = {}
            arguments: Json = parsed if isinstance(parsed, dict) else {}
            recorded.append(ToolCall(name, arguments))
            tools.execute(name, arguments)
        return gemini_response_parser(message, contents)

    return parse


def build_client(
    *,
    base_url: str,
    model: str,
    api_key: str,
    transport: httpx.AsyncBaseTransport,
    response_parser: ResponseParser,
    message_preparer: MessagePreparer,
) -> Any:
    http_client = httpx.AsyncClient(transport=transport, timeout=90.0)
    sdk = openai.AsyncOpenAI(
        api_key=api_key, base_url=base_url, http_client=http_client, max_retries=0
    )
    return OpenAIChatCompletionClient(
        model=model,
        async_client=sdk,
        response_parser=response_parser,
        message_preparer=message_preparer,
    )


async def run_agent_framework(
    *,
    make_client: ClientFactory,
    tools: DeskTools,
    ticket: Ticket,
    now: str,
    provider: str = "groq",
    limits: FrameworkLimits | None = None,
    tracer: Tracer | None = None,
) -> AgentResult:
    settings = limits or FrameworkLimits()
    specs = tools.specs()
    recorded: list[ToolCall] = []
    counter = {"responses": 0}
    parser = make_response_parser(
        tools, recorded, counter, frozenset(s.name for s in specs), tracer
    )
    client = make_client(parser, gemini_message_preparer)
    client.function_invocation_configuration["max_iterations"] = settings.max_iterations
    options: Json = {"temperature": settings.temperature}
    if settings.max_tokens is not None:
        options["max_tokens"] = settings.max_tokens
    agent = client.as_agent(
        instructions=build_system_prompt(tools.requester, now, settings.prompt_version),
        tools=framework_tools(specs, provider),
        middleware=[DeskToolMiddleware(tools, recorded, tracer)],
        default_options=options,
    )
    try:
        response = await agent.run(ticket_message(ticket))
    except Exception as exc:
        message = str(exc)
        if "tool call validation failed" not in message.lower():
            raise
        # The provider refused a tool call that named a tool we did not offer. The call never
        # reached our tool layer; the run is recorded as a provider error, not a wrong action.
        tools.audit.append(
            "provider_error", {"kind": "rejected_tool_call", "message": message[:200]}
        )
        return AgentResult(
            "provider_error",
            "",
            (),
            tuple(recorded),
            counter["responses"],
            Usage(0, 0),
            "provider_error",
        )
    details: Mapping[str, Any] = getattr(response, "usage_details", None) or {}
    usage = Usage(
        int(details.get("input_token_count") or 0), int(details.get("output_token_count") or 0)
    )
    steps = counter["responses"]
    final = tools.final
    if final is not None:
        outcome, reply, citations, stop = final.outcome, final.reply, final.citations, "respond"
    else:
        outcome = "max_steps" if steps >= settings.max_iterations else "no_outcome"
        reply = str(getattr(response, "text", "") or "")
        citations = ()
        stop = "max_steps" if outcome == "max_steps" else "no_tool_call"
    return AgentResult(outcome, reply, citations, tuple(recorded), steps, usage, stop)


def run_agent_framework_sync(**kwargs: Any) -> AgentResult:
    return asyncio.run(run_agent_framework(**kwargs))
