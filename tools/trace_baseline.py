"""Replay DEV cases from a cassette with tracing, check the spans, optionally export (ADR-0038).

Local only (no network, no quota), writes redacted spans to a JSONL file:
    PYTHONPATH=src uv run python tools/trace_baseline.py
Export the spans to Langfuse Cloud (sends data out; synthetic and redacted):
    PYTHONPATH=src uv run python tools/trace_baseline.py --confirm-export
Calibration cases are never replayed or traced. Durations of replayed spans are not latencies.
"""

import argparse
import asyncio
import json
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExportResult
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from northwind_agent.agent.framework_agent import (
    BASES,
    FrameworkLimits,
    MessagePreparer,
    ResponseParser,
    build_client,
)
from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.evals.cassette import CassetteMiss, Mode
from northwind_agent.evals.dataset import Case, parse_cases
from northwind_agent.evals.framework_runner import run_case_framework_async
from northwind_agent.evals.runner import CaseRun
from northwind_agent.keys import DEFAULT_PATH, check_env_file, load_env
from northwind_agent.mock_graph.store import load_store
from northwind_agent.observability.tracing import (
    HOBBY_MONTHLY_UNITS,
    ROUTINE_FRACTION,
    BudgetedExporter,
    JsonlSpanExporter,
    UnitCounter,
    langfuse_exporter,
    langfuse_settings,
    make_tracer,
)
from northwind_agent.policy.index import PolicyIndex, load_policies
from northwind_agent.providers.http_cassette import CassetteTransport

ROOT = Path(__file__).resolve().parent.parent
CLOCK = "2026-12-01T09:00:00Z"
Json = dict[str, Any]


def span_id(span: ReadableSpan) -> int:
    context = span.get_span_context()
    return 0 if context is None else context.span_id


def parent_id(span: ReadableSpan) -> int | None:
    return None if span.parent is None else span.parent.span_id


def check_case(
    case: Case, run: CaseRun, spans: list[ReadableSpan], keys: set[str], notes: Counter[str]
) -> list[str]:
    problems: list[str] = []
    roots = [s for s in spans if s.parent is None]
    agents = [s for s in spans if s.name == "agent.run"]
    if len(roots) != 1 or roots[0].name != "replay.case":
        problems.append(f"{case.id}: expected one replay.case root, found {len(roots)} roots")
    if len(agents) != 1:
        problems.append(f"{case.id}: expected one agent.run span, found {len(agents)}")
        return problems
    agent = agents[0]
    if roots and parent_id(agent) != span_id(roots[0]):
        problems.append(f"{case.id}: agent.run is not a child of replay.case")
    tool_spans = [s for s in spans if s.name == "tool.call"]
    llm_spans = [s for s in spans if s.name == "llm.response"]
    for span in (*tool_spans, *llm_spans):
        if parent_id(span) != span_id(agent):
            problems.append(f"{case.id}: a {span.name} span is not a child of agent.run")
    if len(llm_spans) != run.result.steps:
        problems.append(
            f"{case.id}: {len(llm_spans)} llm.response spans for {run.result.steps} steps"
        )
    expected_tools = sum(1 for e in run.audit if e["event"] == "tool_call")
    if len(tool_spans) != expected_tools:
        notes["tool_span_count_differs"] += 1
    texts = [t.casefold() for t in (case.subject, case.body, run.record.reply) if len(t) >= 8]
    for span in spans:
        for key, value in (span.attributes or {}).items():
            keys.add(key)
            if isinstance(value, str) and any(t in value.casefold() for t in texts):
                problems.append(f"{case.id}: {span.name} attribute {key} contains ticket text")
    return problems


async def main_async(args: argparse.Namespace) -> int:
    results: Json = json.loads(Path(args.results).read_text(encoding="utf-8"))
    provider, model = results["provider"], results["model"]
    ids: list[str] = [r["id"] for r in results["rows"]]
    cases, errors = parse_cases((ROOT / "eval" / "cases" / "cases.jsonl").read_text("utf-8"))
    if errors:
        print(f"{len(errors)} validation error(s) in the cases file")
        return 2
    by_id = {c.id: c for c in cases}
    graph = InProcessGraph(load_store(ROOT))
    policies = PolicyIndex(load_policies(ROOT / "policies"))
    transport = CassetteTransport(Path(args.cassette_dir), Mode.REPLAY)
    memory = InMemorySpanExporter()
    jsonl = Path(args.jsonl)
    jsonl.unlink(missing_ok=True)
    tracer, tracer_provider = make_tracer([memory, JsonlSpanExporter(jsonl)])

    def make_client(parser: ResponseParser, preparer: MessagePreparer) -> Any:
        return build_client(
            base_url=BASES[provider],
            model=model,
            api_key="replay-only",
            transport=transport,
            response_parser=parser,
            message_preparer=preparer,
        )

    all_spans: list[ReadableSpan] = []
    problems: list[str] = []
    keys: set[str] = set()
    notes: Counter[str] = Counter()
    traced = 0
    for case_id in ids:
        case = by_id.get(case_id)
        if case is None or case.calibration:
            continue
        memory.clear()
        try:
            with tracer.start_as_current_span("replay.case") as root:
                root.set_attribute("replay", True)
                root.set_attribute("case.id", case.id)
                root.set_attribute("source.cassette", Path(args.cassette_dir).parent.name)
                root.set_attribute("prompt.version", args.prompt_version)
                run = await run_case_framework_async(
                    case,
                    make_client=make_client,
                    provider=provider,
                    graph=graph,
                    policies=policies,
                    clock=lambda: CLOCK,
                    limits=FrameworkLimits(prompt_version=args.prompt_version),
                    tracer=tracer,
                )
        except CassetteMiss as exc:
            print(f"{case_id}: re-record required: {exc}")
            return 1
        spans = list(memory.get_finished_spans())
        problems.extend(check_case(case, run, spans, keys, notes))
        all_spans.extend(spans)
        traced += 1
    tracer_provider.shutdown()

    names = Counter(s.name for s in all_spans)
    skipped = int(results.get("calibration_cases", 0))
    print(f"traced {traced} non-calibration cases ({skipped} calibration cases skipped)")
    print(f"spans: {len(all_spans)} ({', '.join(f'{k} {v}' for k, v in sorted(names.items()))})")
    print("attribute keys:", ", ".join(sorted(keys)))
    print(
        f"checks: {len(problems)} problems; the tool span count differs from the audit log "
        f"in {notes['tool_span_count_differs']} cases"
    )
    for problem in problems[:20]:
        print("  problem:", problem)
    print(f"local JSONL: {jsonl} ({jsonl.stat().st_size} bytes)")
    month = datetime.now(UTC).strftime("%Y-%m")
    limit = int(HOBBY_MONTHLY_UNITS * ROUTINE_FRACTION)
    counter = UnitCounter(ROOT / ".quota" / "langfuse_units.json")
    used = counter.used(month)
    print(
        f"Langfuse units {month}: {used} used of {limit} allowed here; this replay would add "
        f"{len(all_spans)} ({'fits' if len(all_spans) <= limit - used else 'DOES NOT FIT'})"
    )
    print(f"replay hits {transport.hits}, live calls {transport.live_calls} (must be 0)")
    if problems or transport.live_calls != 0:
        return 1
    if not args.confirm_export:
        print("dry run: nothing was sent (add --confirm-export to send these spans)")
        return 0

    report = check_env_file(DEFAULT_PATH, repo_root=ROOT)
    settings = langfuse_settings(load_env(DEFAULT_PATH)) if report.ok else None
    if settings is None:
        print("Langfuse keys are missing or the keys file has a problem; run tools/check_keys.py")
        return 1
    if len(all_spans) > limit - used:
        print("ABORT: the spans do not fit the monthly allowance; nothing was sent")
        return 1
    print(f"exporting {len(all_spans)} spans to {settings.endpoint.split('/api/')[0]}")
    exporter = BudgetedExporter(langfuse_exporter(settings), counter, month=month, limit=limit)
    failures = 0
    for start in range(0, len(all_spans), 64):
        if exporter.export(all_spans[start : start + 64]) != SpanExportResult.SUCCESS:
            failures += 1
    exporter.force_flush()
    exporter.shutdown()
    print(
        f"export done: {failures} failed batches, {exporter.dropped} dropped, units used "
        f"{counter.used(month)} of {limit} (a failed batch still counts against the allowance)"
    )
    return 0 if failures == 0 and exporter.dropped == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Replay with tracing and export (ADR-0038)")
    parser.add_argument(
        "--results", default=str(ROOT / "runs" / "baseline_dev_gemini_gemini-3.5-flash-lite.json")
    )
    parser.add_argument(
        "--cassette-dir",
        default=str(ROOT / "runs" / "cassettes" / "baseline_dev1" / "gemini-3.5-flash-lite"),
    )
    parser.add_argument("--prompt-version", default="v1")
    parser.add_argument(
        "--jsonl", default=str(ROOT / "runs" / "traces" / "baseline_dev_spans.jsonl")
    )
    parser.add_argument("--confirm-export", action="store_true")
    return asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
