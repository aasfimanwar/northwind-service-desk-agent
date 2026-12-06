"""Tracing wrappers for the provider and the tool layer (ADR-0028).

Only names, counts, token numbers and decision codes are recorded. Ticket text, replies and
tool arguments never reach a span.
"""

from collections.abc import Iterator
from typing import Any

from opentelemetry.trace import Tracer

from northwind_agent.desk.audit import AuditLog
from northwind_agent.desk.graph_client import GraphGet
from northwind_agent.desk.proposals import ProposeDeskTools
from northwind_agent.policy.index import PolicyIndex
from northwind_agent.providers.types import ChatRequest, ChatResponse, Provider

Json = dict[str, Any]


class TracingProvider:
    def __init__(self, inner: Provider, tracer: Tracer) -> None:
        self._inner = inner
        self._tracer = tracer

    def complete(self, request: ChatRequest) -> ChatResponse:
        with self._tracer.start_as_current_span("llm.call") as span:
            span.set_attribute("gen_ai.system", request.provider)
            span.set_attribute("gen_ai.request.model", request.model)
            span.set_attribute("llm.messages", len(request.messages))
            span.set_attribute("llm.tools_offered", len(request.tools))
            response = self._inner.complete(request)
            span.set_attribute("gen_ai.usage.input_tokens", response.usage.input_tokens)
            span.set_attribute("gen_ai.usage.output_tokens", response.usage.output_tokens)
            span.set_attribute("llm.finish_reason", response.finish_reason)
            span.set_attribute("llm.tool_calls", len(response.tool_calls))
            return response


class TracedProposeDeskTools(ProposeDeskTools):
    def __init__(
        self,
        *,
        tracer: Tracer,
        graph: GraphGet,
        policies: PolicyIndex,
        audit: AuditLog,
        requester: str,
        now: str,
        request_ids: Iterator[str] | None = None,
    ) -> None:
        super().__init__(
            graph=graph,
            policies=policies,
            audit=audit,
            requester=requester,
            now=now,
            request_ids=request_ids,
        )
        self._tracer = tracer

    def execute(self, name: str, arguments: Json) -> Json:
        with self._tracer.start_as_current_span("tool.call") as span:
            span.set_attribute("tool.name", name)
            result = super().execute(name, arguments)
            entry = self.audit.entries[-1]
            span.set_attribute("tool.decision", str(entry["data"].get("decision", entry["event"])))
            if "error" in result:
                span.set_attribute("tool.error_code", str(result["error"].get("code", "")))
            return result
