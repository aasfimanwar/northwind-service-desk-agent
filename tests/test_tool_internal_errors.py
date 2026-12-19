"""An unexpected exception inside a tool is audited and hidden from the model."""

import json
from pathlib import Path
from typing import Any

from northwind_agent.desk.audit import AuditLog
from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.desk.tools import DeskTools
from northwind_agent.mock_graph.store import load_store
from northwind_agent.policy.index import PolicyIndex

ROOT = Path(__file__).resolve().parent.parent
CLOCK = "2026-12-01T09:00:00Z"
LEAK_MARKER = "ticket text that must not be logged"

Json = dict[str, Any]


def boom(arguments: Json) -> Json:
    raise RuntimeError(LEAK_MARKER)


def test_an_unexpected_tool_exception_is_audited_without_its_text() -> None:
    graph = InProcessGraph(load_store(ROOT, include_generated=False))
    audit = AuditLog("test", lambda: CLOCK)
    tools = DeskTools(
        graph=graph,
        policies=PolicyIndex([]),
        audit=audit,
        requester="tom.hargreaves@northwind.example",
    )
    tools._handlers["search_policies"] = boom
    result = tools.execute("search_policies", {"query": "anything"})
    assert result["error"]["code"] == "internal_error"
    assert LEAK_MARKER not in json.dumps(result)
    entry = audit.entries[-1]["data"]
    assert entry["decision"] == "error"
    assert entry["code"] == "internal_error"
    assert entry["error_type"] == "RuntimeError"
    assert LEAK_MARKER not in json.dumps(audit.entries)
