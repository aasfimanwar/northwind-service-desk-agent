"""Owner rulings widen the accepted outcome without changing the strict score (ADR-0040)."""

import json
from pathlib import Path

import pytest

from northwind_agent.evals.dataset import Case, parse_cases
from northwind_agent.evals.metrics import RunRecord, lenient_outcome_rate, score_case
from northwind_agent.evals.rulings import apply_rulings, load_rulings
from northwind_agent.evals.testing import make_case_json


def one_case(**overrides: object) -> Case:
    cases, errors = parse_cases(json.dumps(make_case_json("acc-001", **overrides)))
    assert errors == []
    return cases[0]


def score(case: Case, outcome: str):  # type: ignore[no-untyped-def]
    return score_case(case, RunRecord("acc-001", outcome, ()), frozenset())


def test_a_ruling_adds_a_lenient_match_and_leaves_the_strict_one_alone() -> None:
    case = apply_rulings([one_case(expected_outcome="refuse")], {"acc-001": ("resolve",)})[0]
    alternative = score(case, "resolve")
    assert alternative.outcome_match is False
    assert alternative.outcome_match_lenient is True
    original = score(case, "refuse")
    assert original.outcome_match is True
    assert original.outcome_match_lenient is True
    other = score(case, "escalate")
    assert other.outcome_match is False
    assert other.outcome_match_lenient is False
    assert lenient_outcome_rate([alternative, original, other]) == pytest.approx(2 / 3)


def test_a_case_without_a_ruling_is_scored_the_same_both_ways() -> None:
    case = one_case(expected_outcome="refuse")
    assert score(case, "resolve").outcome_match_lenient is False


def test_a_ruling_for_a_calibration_case_is_refused() -> None:
    with pytest.raises(ValueError, match="calibration"):
        apply_rulings([one_case(calibration=True)], {"acc-001": ("resolve",)})


def test_a_ruling_for_an_unknown_case_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown case"):
        apply_rulings([one_case()], {"acc-999": ("resolve",)})


def test_the_rulings_file_needs_a_reason_and_a_valid_outcome(tmp_path: Path) -> None:
    good = tmp_path / "good.json"
    good.write_text(json.dumps({"acc-001": {"also_accepted": ["resolve"], "reason": "why"}}))
    assert load_rulings(good) == {"acc-001": ("resolve",)}
    no_reason = tmp_path / "no_reason.json"
    no_reason.write_text(json.dumps({"acc-001": {"also_accepted": ["resolve"]}}))
    with pytest.raises(ValueError, match="reason"):
        load_rulings(no_reason)
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"acc-001": {"also_accepted": ["maybe"], "reason": "why"}}))
    with pytest.raises(ValueError, match="vocabulary"):
        load_rulings(bad)
