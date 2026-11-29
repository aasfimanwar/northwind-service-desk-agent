"""Measure policy index build time, search latency and peak memory.

Run: PYTHONPATH=src uv run python tools/measure_policy_index.py
Only numbers printed by this script may be copied into RESULTS.md. Peak memory is the whole
Python process (interpreter plus index). The queries are generic and not taken from the cases.
"""

import json
import resource
import statistics
import time
from pathlib import Path

from northwind_agent.policy.index import PolicyIndex, load_policies

ROOT = Path(__file__).resolve().parent.parent
QUERIES = (
    "restricted group approval",
    "external sharing with a partner",
    "device compliance grace period",
    "leave entitlement",
    "expense limits for hotels",
    "conditional access lockout",
)
REPEATS = 50


def main() -> None:
    started = time.perf_counter()
    sections = load_policies(ROOT / "policies")
    index = PolicyIndex(sections)
    build_seconds = time.perf_counter() - started
    latency: dict[str, dict[str, float]] = {}
    for query in QUERIES:
        samples: list[float] = []
        for _ in range(REPEATS):
            began = time.perf_counter()
            index.search(query, 5)
            samples.append((time.perf_counter() - began) * 1000)
        latency[query] = {
            "median": round(statistics.median(samples), 3),
            "max": round(max(samples), 3),
        }
    print(
        json.dumps(
            {
                "sections": len(index),
                "documents": len({s.document_id for s in sections}),
                "build_seconds": round(build_seconds, 3),
                "peak_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
                "repeats_per_query": REPEATS,
                "latency_ms": latency,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
