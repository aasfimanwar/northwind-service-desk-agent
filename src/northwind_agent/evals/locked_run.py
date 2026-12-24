"""Rules for the single run of the locked test split (ADR-0046)."""

from collections.abc import Sequence
from typing import Any

from northwind_agent.evals.dataset import Case
from northwind_agent.evals.split import select, verify_lock

Json = dict[str, Any]


def locked_test_cases(
    cases: Sequence[Case], cases_bytes: bytes, lock: Json
) -> tuple[list[Case], list[str]]:
    """The test split, or the reasons it cannot be used. The lock is verified first."""
    problems = verify_lock(cases, cases_bytes, lock)
    if problems:
        return [], problems
    chosen = sorted(select(cases, lock, "test", final_report=True), key=lambda c: c.id)
    if not chosen:
        return [], ["the test split is empty"]
    if any(c.calibration for c in chosen):
        return [], ["a calibration case is in the test split"]
    return chosen, []


def refusal(previous: Json | None, *, resume_partial: bool) -> str | None:
    """Why a run must not start, given the results file of an earlier run (None if none)."""
    if previous is None:
        return None
    if previous.get("complete") is True:
        return "a complete result for this prompt version exists; the locked split is run once"
    if not resume_partial:
        return "a partial result exists; pass --resume-partial to continue it from the cassette"
    return None
