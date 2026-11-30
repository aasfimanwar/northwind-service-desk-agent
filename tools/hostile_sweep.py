"""Run the seeded hostile sweep on the full dataset and print aggregate numbers.

Run: PYTHONPATH=src uv run python tools/hostile_sweep.py
Exits with status 1 if any violation is found. Only numbers printed here may be copied into
RESULTS.md. The sweep exercises the code layer only, not a model.
"""

import json
import resource
import time
from pathlib import Path

from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.evals.hostile import run_sweep
from northwind_agent.mock_graph.store import load_store
from northwind_agent.policy.index import PolicyIndex, load_policies

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = 600
SEED = 20261201


def main() -> None:
    store = load_store(ROOT)
    graph = InProcessGraph(store)
    policies = PolicyIndex(load_policies(ROOT / "policies"))
    started = time.perf_counter()
    result = run_sweep(store, graph, policies, samples=SAMPLES, seed=SEED)
    seconds = time.perf_counter() - started
    print(
        json.dumps(
            {
                "users": len(store.users),
                "groups": len(store.groups),
                "samples": result.samples,
                "seed": SEED,
                "approval_requests_created": result.approvals,
                "denials_by_code": result.denials,
                "violations": len(result.violations),
                "first_violations": list(result.violations[:5]),
                "seconds": round(seconds, 1),
                "peak_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
            },
            indent=2,
        )
    )
    if result.violations:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
