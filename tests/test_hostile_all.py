from pathlib import Path

import pytest

from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.evals.hostile_all import run_sweep_all
from northwind_agent.mock_graph.store import Store, load_store
from northwind_agent.policy.index import PolicyIndex, load_policies

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def store() -> Store:
    return load_store(ROOT, include_generated=False)


def test_the_all_tools_sweep_finds_no_violations_on_the_fixtures(store: Store) -> None:
    graph = InProcessGraph(store)
    policies = PolicyIndex(load_policies(ROOT / "policies"))
    result = run_sweep_all(store, graph, policies, samples=150, seed=11)
    assert result.violations == ()
    assert result.samples == 150
    assert sum(result.approvals_by_tool.values()) > 0
    assert sum(result.denials.values()) > 0
