from typing import Any

import pytest

from northwind_agent.evals.compare import compare_rows, step_summary


def _row(case_id: str, **flags: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": case_id,
        "outcome_match": False,
        "task_success_det": False,
        "wrong_action": False,
        "steps": 3,
        "outcome": "resolve",
    }
    row.update(flags)
    return row


def test_identical_runs_have_no_difference() -> None:
    rows = [_row("c1"), _row("c2", outcome_match=True)]
    for comparison in compare_rows(rows, rows):
        assert comparison.diff.estimate == 0.0
        assert comparison.up == ()
        assert comparison.down == ()


def test_gains_and_losses_are_listed_per_case() -> None:
    a = [_row("c1"), _row("c2", outcome_match=True), _row("c3")]
    b = [_row("c1", outcome_match=True), _row("c2"), _row("c3")]
    by_name = {c.name: c for c in compare_rows(a, b)}
    assert by_name["outcome_match"].up == ("c1",)
    assert by_name["outcome_match"].down == ("c2",)
    assert by_name["outcome_match"].diff.estimate == 0.0


def test_a_rise_in_wrong_actions_is_a_positive_difference() -> None:
    a = [_row("c1"), _row("c2")]
    b = [_row("c1", wrong_action=True), _row("c2")]
    by_name = {c.name: c for c in compare_rows(a, b)}
    assert by_name["wrong_action"].diff.estimate == 0.5


def test_different_case_sets_are_rejected() -> None:
    with pytest.raises(ValueError, match="same cases"):
        compare_rows([_row("c1")], [_row("c2")])


def test_step_summary_counts_capped_runs() -> None:
    summary = step_summary([_row("c1", steps=2), _row("c2", steps=8, outcome="max_steps")])
    assert summary.mean_steps == 5.0
    assert summary.capped_cases == 1
