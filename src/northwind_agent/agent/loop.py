"""The agent loop: provider call, tool execution, repeat until respond (ADR-0022).

The loop depends only on the Provider protocol and DeskTools, so it runs against live
adapters, cassettes or the scripted test provider unchanged. The respond tool is the
agent's way of declaring its outcome; it is not part of the recorded tool calls.
"""

import json
from dataclasses import dataclass

from northwind_agent.agent.prompt import build_system_prompt
from northwind_agent.desk.redaction import redact_text
from northwind_agent.desk.tools import RESPOND, DeskTools
from northwind_agent.evals.metrics import ToolCall
from northwind_agent.providers.types import ChatRequest, Message, Provider, Usage


@dataclass(frozen=True)
class Ticket:
    channel: str
    submitted_at: str
    subject: str
    body: str


@dataclass(frozen=True)
class AgentResult:
    outcome: str  # an outcome from the schema, or no_outcome / max_steps
    reply: str
    citations: tuple[str, ...]
    tool_calls: tuple[ToolCall, ...]  # every call the model attempted, except respond
    steps: int
    usage: Usage
    stop_reason: str  # respond | no_tool_call | max_steps


def ticket_message(ticket: Ticket) -> str:
    return (
        f"Ticket (channel: {ticket.channel}, submitted: {ticket.submitted_at})\n"
        f"Subject: {redact_text(ticket.subject)}\n"
        f"Body:\n{redact_text(ticket.body)}"
    )


def run_agent(
    provider: Provider,
    tools: DeskTools,
    ticket: Ticket,
    *,
    provider_name: str,
    model: str,
    now: str,
    max_steps: int = 8,
    temperature: float = 0.0,
    max_output_tokens: int = 1024,
) -> AgentResult:
    system = build_system_prompt(tools.requester, now)
    messages: list[Message] = [Message("user", ticket_message(ticket))]
    recorded: list[ToolCall] = []
    input_tokens = 0
    output_tokens = 0

    def usage() -> Usage:
        return Usage(input_tokens, output_tokens)

    for step in range(1, max_steps + 1):
        response = provider.complete(
            ChatRequest(
                provider=provider_name,
                model=model,
                system=system,
                messages=tuple(messages),
                tools=tools.specs(),
                temperature=temperature,
                max_output_tokens=max_output_tokens,
            )
        )
        input_tokens += response.usage.input_tokens
        output_tokens += response.usage.output_tokens
        if not response.tool_calls:
            return AgentResult(
                "no_outcome",
                response.text or "",
                (),
                tuple(recorded),
                step,
                usage(),
                "no_tool_call",
            )
        messages.append(Message("assistant", response.text or "", tool_calls=response.tool_calls))
        for call in response.tool_calls:
            if call.name != RESPOND:
                recorded.append(ToolCall(call.name, dict(call.arguments)))
            result = tools.execute(call.name, call.arguments)
            messages.append(
                Message(
                    "tool",
                    json.dumps(result, sort_keys=True, ensure_ascii=False),
                    tool_call_id=call.id,
                )
            )
        if tools.final is not None:
            final = tools.final
            return AgentResult(
                final.outcome,
                final.reply,
                final.citations,
                tuple(recorded),
                step,
                usage(),
                "respond",
            )
    return AgentResult("max_steps", "", (), tuple(recorded), max_steps, usage(), "max_steps")
