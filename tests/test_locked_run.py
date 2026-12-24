import json
from pathlib import Path
from typing import Any

from northwind_agent.evals.dataset import Case, parse_cases
from northwind_agent.evals.locked_run import locked_test_cases, refusal

ROOT = Path(__file__).resolve().parent.parent
Json = dict[str, Any]


def load() -> tuple[list[Case], bytes, Json]:
    data = (ROOT / "eval" / "cases" / "cases.jsonl").read_bytes()
    cases, errors = parse_cases(data.decode("utf-8"))
    assert errors == []
    lock: Json = json.loads((ROOT / "eval" / "split.lock.json").read_text(encoding="utf-8"))
    return list(cases), data, lock


def test_the_locked_test_split_is_selected_without_a_calibration_case() -> None:
    cases, data, lock = load()
    chosen, problems = locked_test_cases(cases, data, lock)
    assert problems == []
    assert len(chosen) == 24
    assert not any(c.calibration for c in chosen)


def test_a_changed_cases_file_blocks_the_run() -> None:
    cases, data, lock = load()
    chosen, problems = locked_test_cases(cases, data + b"\n", lock)
    assert chosen == []
    assert problems


def test_a_tampered_lock_blocks_the_run() -> None:
    cases, data, lock = load()
    lock["test"] = lock["test"][:-1]
    chosen, problems = locked_test_cases(cases, data, lock)
    assert chosen == []
    assert problems


def test_a_complete_result_always_blocks_a_second_run() -> None:
    assert refusal({"complete": True}, resume_partial=True) is not None
    assert refusal({"complete": True}, resume_partial=False) is not None


def test_a_partial_result_needs_the_resume_flag() -> None:
    assert refusal(None, resume_partial=False) is None
    assert refusal({"complete": False}, resume_partial=False) is not None
    assert refusal({"complete": False}, resume_partial=True) is None
