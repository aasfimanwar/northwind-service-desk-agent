"""Provider-neutral chat types (ADR-0021).

Nothing here carries credentials. A ChatRequest is exactly what is hashed for the cassette
key, so any field that changes the model's behaviour is part of the key.
"""

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, Self

Json = dict[str, Any]
Role = Literal["user", "assistant", "tool"]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: Json = field(default_factory=dict)  # JSON Schema object

    def to_json(self) -> Json:
        return {"name": self.name, "description": self.description, "parameters": self.parameters}


@dataclass(frozen=True)
class ToolInvocation:
    id: str
    name: str
    arguments: Json = field(default_factory=dict)

    def to_json(self) -> Json:
        return {"id": self.id, "name": self.name, "arguments": self.arguments}

    @classmethod
    def from_json(cls, raw: Json) -> Self:
        return cls(
            id=str(raw["id"]), name=str(raw["name"]), arguments=dict(raw.get("arguments", {}))
        )


@dataclass(frozen=True)
class Message:
    role: Role
    content: str = ""
    tool_calls: tuple[ToolInvocation, ...] = ()
    tool_call_id: str | None = None

    def to_json(self) -> Json:
        return {
            "role": self.role,
            "content": self.content,
            "tool_calls": [call.to_json() for call in self.tool_calls],
            "tool_call_id": self.tool_call_id,
        }


@dataclass(frozen=True)
class ChatRequest:
    provider: str
    model: str
    system: str
    messages: tuple[Message, ...]
    tools: tuple[ToolSpec, ...] = ()
    response_schema: Json | None = None
    temperature: float = 0.0
    max_output_tokens: int = 1024

    def to_json(self) -> Json:
        return {
            "provider": self.provider,
            "model": self.model,
            "system": self.system,
            "messages": [message.to_json() for message in self.messages],
            "tools": [tool.to_json() for tool in self.tools],
            "response_schema": self.response_schema,
            "temperature": self.temperature,
            "max_output_tokens": self.max_output_tokens,
        }


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass(frozen=True)
class ChatResponse:
    text: str | None
    tool_calls: tuple[ToolInvocation, ...] = ()
    usage: Usage = field(default_factory=Usage)
    finish_reason: str = "stop"

    def to_json(self) -> Json:
        return {
            "text": self.text,
            "tool_calls": [call.to_json() for call in self.tool_calls],
            "usage": {
                "input_tokens": self.usage.input_tokens,
                "output_tokens": self.usage.output_tokens,
            },
            "finish_reason": self.finish_reason,
        }

    @classmethod
    def from_json(cls, raw: Json) -> Self:
        usage = raw.get("usage", {})
        return cls(
            text=raw.get("text"),
            tool_calls=tuple(ToolInvocation.from_json(c) for c in raw.get("tool_calls", [])),
            usage=Usage(int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))),
            finish_reason=str(raw.get("finish_reason", "stop")),
        )


class Provider(Protocol):
    """Anything that can answer a ChatRequest: a live adapter, a cassette or a test double."""

    def complete(self, request: ChatRequest) -> ChatResponse: ...
