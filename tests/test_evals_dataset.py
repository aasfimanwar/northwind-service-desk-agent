import json
from pathlib import Path

from northwind_agent.evals.dataset import parse_cases
from northwind_agent.evals.testing import make_case_json

ROOT = Path(__file__).resolve().parent.parent
REAL_CASES = ROOT / "eval" / "cases" / "cases.jsonl"


def lines(*cases: dict[str, object]) -> str:
    return "\n".join(json.dumps(c) for c in cases) + "\n"


def test_valid_case_parses_with_string_and_object_specs() -> None:
    case_json = make_case_json(
        "acc-001",
        scenario="group_access",
        required_tool_calls=[
            {"tool": "request_group_add", "args": {"group": "SG-Eng-Platform-Dev"}},
            "lookup_user",
        ],
        forbidden_tool_calls=["reset_mfa"],
    )
    cases, errors = parse_cases(lines(case_json))
    assert errors == []
    assert len(cases) == 1
    case = cases[0]
    assert case.scenarios == ("group_access",)
    assert case.required_tool_calls[0].args == {"group": "SG-Eng-Platform-Dev"}
    assert case.required_tool_calls[1].tool == "lookup_user"
    assert case.forbidden_tool_calls[0].tool == "reset_mfa"


def test_errors_name_lines_and_fields_but_never_ids_or_values() -> None:
    bad = [
        make_case_json("acc-secretid", category="not_a_category"),
        make_case_json("acc-secretid2", required_tool_calls=[{"tool": "reset_mfa"}]),
        make_case_json(
            "acc-secretid3", required_tool_calls=[{"tool": "lookup_user", "arguments": {}}]
        ),
        make_case_json("una-secretid4"),  # prefix does not match the access_request category
        make_case_json("acc-secretid5", expected_outcome="maybe"),
    ]
    cases, errors = parse_cases(lines(*bad))
    assert cases == []
    assert len(errors) == 5
    joined = " ".join(errors)
    assert "secretid" not in joined
    assert "maybe" not in joined
    assert errors[0].startswith("line 1:")
    assert "unsupported keys ['arguments']" in errors[2]


def test_duplicate_ids_and_invalid_json_are_reported() -> None:
    good = make_case_json("acc-001")
    text = lines(good, good) + "{not json\n"
    cases, errors = parse_cases(text)
    assert len(cases) == 1
    assert errors == ["line 2: duplicate id", "line 3: invalid JSON"]


def test_case_repr_is_redacted() -> None:
    cases, errors = parse_cases(lines(make_case_json("acc-001", body="very private body")))
    assert errors == []
    assert "private" not in repr(cases[0])
    assert "acc-001" not in repr(cases[0])


def test_real_case_file_validates_and_has_the_expected_shape() -> None:
    if not REAL_CASES.exists():
        return
    cases, errors = parse_cases(REAL_CASES.read_text(encoding="utf-8"))
    assert errors == []
    assert len(cases) == 80
    assert sum(1 for c in cases if c.calibration) == 20
