import pytest

from northwind_agent.evals.calibration import (
    GRADE_COLUMN,
    agreement,
    parse_grade,
    read_grades,
    wilson,
)


def test_parse_grade_accepts_yes_and_no_forms_only() -> None:
    assert parse_grade(" Yes ") is True
    assert parse_grade("N") is False
    assert parse_grade("") is None
    assert parse_grade("maybe") is None


def test_wilson_matches_a_known_interval() -> None:
    low, high = wilson(5, 10)
    assert low == pytest.approx(0.2366, abs=0.001)
    assert high == pytest.approx(0.7634, abs=0.001)


def test_wilson_rejects_bad_input() -> None:
    with pytest.raises(ValueError, match="n must be positive"):
        wilson(0, 0)
    with pytest.raises(ValueError, match="between 0 and n"):
        wilson(3, 2)


def test_agreement_counts_and_rates() -> None:
    pairs = [(True, True)] * 3 + [(True, False)] + [(False, False)] * 2 + [(False, True)]
    result = agreement(pairs).to_json()
    assert result["n"] == 7
    assert result["table"] == {
        "judge_yes_human_yes": 3,
        "judge_yes_human_no": 1,
        "judge_no_human_yes": 1,
        "judge_no_human_no": 2,
    }
    assert result["when_judge_says_all_present"]["agree"] == 3
    assert result["when_judge_says_all_present"]["n"] == 4
    assert result["when_judge_says_not_all"]["agree"] == 2
    assert result["when_judge_says_not_all"]["n"] == 3
    assert result["overall_agreement"]["agree"] == 5


def test_agreement_without_any_judge_yes_has_no_rate_for_it() -> None:
    result = agreement([(False, False)]).to_json()
    assert result["when_judge_says_all_present"] is None
    assert result["when_judge_says_not_all"]["agree"] == 1


def test_read_grades_flags_blank_and_invalid_rows() -> None:
    text = f"item,reply,{GRADE_COLUMN}\nG01,a,yes\nG02,b,\nG03,c,maybe\nG04,d,No\n"
    grades, bad = read_grades(text)
    assert grades == {"G01": True, "G04": False}
    assert bad == [3, 4]


def test_read_grades_requires_the_headers() -> None:
    with pytest.raises(ValueError, match="headers"):
        read_grades("a,b\n1,2\n")
