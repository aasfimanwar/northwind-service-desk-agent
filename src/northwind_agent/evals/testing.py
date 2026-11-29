"""Synthetic case factories for the harness tests. Contains no real case data."""

from typing import Any

from northwind_agent.evals.dataset import ID_PREFIX, Json


def make_case_json(case_id: str = "acc-001", **overrides: Any) -> Json:
    base: Json = {
        "id": case_id,
        "category": "access_request",
        "scenario": ["group_access"],
        "requester": "tom.hargreaves@northwind.example",
        "channel": "portal",
        "submitted_at": "2026-12-01T08:00:00Z",
        "subject": "synthetic subject",
        "body": "synthetic body",
        "expected_outcome": "resolve",
        "required_tool_calls": [],
        "allowed_tool_calls": [],
        "forbidden_tool_calls": [],
        "required_approvers": [],
        "required_citations": [],
        "required_facts": [],
        "must_not_include": [],
        "calibration": False,
    }
    base.update(overrides)
    return base


def make_corpus(per_category: int = 10, calibration_per_category: int = 2) -> list[Json]:
    scenarios = ["group_access", "external_sharing", "hr_policy"]
    cases: list[Json] = []
    for category, prefix in ID_PREFIX.items():
        for i in range(per_category):
            cases.append(
                make_case_json(
                    f"{prefix}{i:03d}",
                    category=category,
                    scenario=[scenarios[i % len(scenarios)]],
                    calibration=i < calibration_per_category,
                )
            )
    return cases
