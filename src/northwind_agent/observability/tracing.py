"""OpenTelemetry setup: in-memory, redacted JSONL and Langfuse exporters (ADR-0028).

Spans carry names, counts, token numbers and decision codes. Ticket text, replies and tool
arguments are never put on a span. The JSONL exporter redacts everything it writes as a
second line of defence. Exporting to Langfuse is capped per calendar month.
"""

import base64
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)
from opentelemetry.trace import Tracer

from northwind_agent.desk.redaction import redact_json

DEFAULT_HOST = "https://cloud.langfuse.com"
INGESTION_VERSION = "4"
HOBBY_MONTHLY_UNITS = 50_000  # from the public pricing page, 2026-12-05; not from the console
ROUTINE_FRACTION = 0.25
SERVICE_NAME = "northwind-service-desk-agent"


def span_record(span: ReadableSpan) -> dict[str, Any]:
    context = span.get_span_context()
    parent = span.parent
    start = span.start_time or 0
    end = span.end_time or start
    record: dict[str, Any] = {
        "name": span.name,
        "trace_id": format(context.trace_id, "032x") if context is not None else None,
        "span_id": format(context.span_id, "016x") if context is not None else None,
        "parent_id": format(parent.span_id, "016x") if parent is not None else None,
        "start_ns": start,
        "duration_ms": round((end - start) / 1_000_000, 3),
        "status": span.status.status_code.name,
        "attributes": dict(span.attributes or {}),
    }
    redacted: dict[str, Any] = redact_json(record)
    return redacted


class JsonlSpanExporter(SpanExporter):
    """Writes one redacted JSON line per finished span."""

    def __init__(self, path: Path) -> None:
        self._path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        with self._path.open("a", encoding="utf-8", newline="\n") as handle:
            for span in spans:
                handle.write(json.dumps(span_record(span), sort_keys=True) + "\n")
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        return None

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


class UnitCounter:
    """Counts exported spans per calendar month in a small JSON file."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def _load(self) -> dict[str, int]:
        if not self._path.exists():
            return {}
        data: dict[str, int] = json.loads(self._path.read_text(encoding="utf-8"))
        return data

    def used(self, month: str) -> int:
        return int(self._load().get(month, 0))

    def add(self, month: str, count: int) -> int:
        data = self._load()
        data[month] = int(data.get(month, 0)) + count
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return data[month]


class BudgetedExporter(SpanExporter):
    """Passes spans to another exporter until the monthly limit is reached, then drops them."""

    def __init__(
        self, inner: SpanExporter, counter: UnitCounter, *, month: str, limit: int
    ) -> None:
        self._inner = inner
        self._counter = counter
        self._month = month
        self._limit = limit
        self.dropped = 0

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        room = max(0, self._limit - self._counter.used(self._month))
        allowed = list(spans[:room])
        self.dropped += len(spans) - len(allowed)
        if not allowed:
            return SpanExportResult.SUCCESS
        result = self._inner.export(allowed)
        self._counter.add(self._month, len(allowed))
        return result

    def shutdown(self) -> None:
        self._inner.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._inner.force_flush(timeout_millis)


@dataclass(frozen=True)
class LangfuseSettings:
    endpoint: str
    headers: dict[str, str]


def langfuse_settings(env: Mapping[str, str]) -> LangfuseSettings | None:
    """OTLP/HTTP settings for Langfuse from the environment, or None when keys are absent."""
    public = env.get("LANGFUSE_PUBLIC_KEY", "").strip()
    secret = env.get("LANGFUSE_SECRET_KEY", "").strip()
    if not public or not secret:
        return None
    host = env.get("LANGFUSE_HOST", DEFAULT_HOST).strip().rstrip("/")
    if not host.startswith(("https://", "http://localhost", "http://127.0.0.1")):
        raise ValueError("LANGFUSE_HOST must use https (or be a localhost address)")
    token = base64.b64encode(f"{public}:{secret}".encode()).decode()
    return LangfuseSettings(
        endpoint=f"{host}/api/public/otel/v1/traces",
        headers={
            "Authorization": f"Basic {token}",
            "x-langfuse-ingestion-version": INGESTION_VERSION,
        },
    )


def langfuse_exporter(settings: LangfuseSettings) -> SpanExporter:
    return OTLPSpanExporter(endpoint=settings.endpoint, headers=settings.headers)


def make_tracer(
    exporters: Sequence[SpanExporter], *, batch: bool = False
) -> tuple[Tracer, TracerProvider]:
    """A tracer on its own provider (no global state). Call provider.shutdown() to flush."""
    provider = TracerProvider(resource=Resource.create({"service.name": SERVICE_NAME}))
    for exporter in exporters:
        processor = BatchSpanProcessor(exporter) if batch else SimpleSpanProcessor(exporter)
        provider.add_span_processor(processor)
    return provider.get_tracer("northwind_agent"), provider
