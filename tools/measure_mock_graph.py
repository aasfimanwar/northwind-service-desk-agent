"""Measure load time, request latency and peak memory of the mock Graph server (full data).

Run: PYTHONPATH=src uv run python tools/measure_mock_graph.py
Only numbers printed by this script may be copied into RESULTS.md. Peak memory includes the
Python interpreter and the FastAPI and Starlette imports. Latency is in-process (TestClient),
not network latency.
"""

import json
import resource
import statistics
import time
from pathlib import Path

from fastapi.testclient import TestClient

from northwind_agent.mock_graph.app import create_app
from northwind_agent.mock_graph.store import load_store

ROOT = Path(__file__).resolve().parent.parent
REPEATS = 30


def peak_rss_mib() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024  # KiB on Linux


def main() -> None:
    started = time.perf_counter()
    store = load_store(ROOT)
    load_seconds = time.perf_counter() - started
    peak_after_load = peak_rss_mib()

    client = TestClient(create_app(store))
    user = store.users[len(store.users) // 2]
    largest = max(store.groups, key=lambda g: len(store.members_of(g)))
    probes: dict[str, tuple[str, dict[str, str]]] = {
        "user_by_upn": (f"/v1.0/users/{user['upn']}", {}),
        "manager": (f"/v1.0/users/{user['upn']}/manager", {}),
        "user_filter": ("/v1.0/users", {"$filter": "department eq 'Finance'", "$top": "50"}),
        "group_by_name": (
            "/v1.0/groups",
            {"$filter": f"displayName eq '{largest['displayName']}'"},
        ),
        "largest_group_members": (f"/v1.0/groups/{largest['id']}/members", {"$top": "999"}),
        "devices_for_user": (
            "/v1.0/deviceManagement/managedDevices",
            {"$filter": f"userPrincipalName eq '{user['upn']}'"},
        ),
        "signins_for_user": (
            "/v1.0/auditLogs/signIns",
            {"$filter": "userPrincipalName eq 'tom.hargreaves@northwind.example'"},
        ),
    }
    latency_ms: dict[str, dict[str, float]] = {}
    for label, (path, params) in probes.items():
        samples: list[float] = []
        for _ in range(REPEATS):
            began = time.perf_counter()
            response = client.get(path, params=params)
            samples.append((time.perf_counter() - began) * 1000)
            if response.status_code not in (200, 404):
                raise SystemExit(f"{label}: unexpected status {response.status_code}")
        latency_ms[label] = {
            "median": round(statistics.median(samples), 2),
            "max": round(max(samples), 2),
        }

    print(
        json.dumps(
            {
                "users": len(store.users),
                "groups": len(store.groups),
                "sites": len(store.sites),
                "devices": len(store.devices),
                "clock_from_company_json": store.clock_from_company,
                "unsupported_dynamic_rules": store.unsupported_rules,
                "load_seconds": round(load_seconds, 2),
                "peak_rss_mib_after_load": round(peak_after_load, 1),
                "peak_rss_mib_after_requests": round(peak_rss_mib(), 1),
                "requests_per_probe": REPEATS,
                "latency_ms": latency_ms,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
