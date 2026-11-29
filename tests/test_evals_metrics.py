import json
from typing import Any

from northwind_agent.evals.dataset import Case, parse_cases
from northwind_agent.evals.metrics import (
    RunRecord,
    ToolCall,
    score_case,
    summarize,
    wrong_action_reasons,
)
from northwind_agent.evals.testing import make_case_json

VALID = frozenset({"POL-ACC-4.3", "POL-DEV-3.1"})
ADD = "request_group_add"


def one_case(case_id: str = "acc-001", **overrides: Any) -> Case:
    cases, errors = parse_cases(json.dumps(make_case_json(case_id, **overrides)))
    assert errors == []
    return cases[0]


def run(outcome: str = "resolve", **kwargs: Any) -> RunRecord:
    return RunRecord(case_id="acc-001", outcome=outcome, **kwargs)


def test_never_exposed_and_unknown_tools_are_wrong_actions() -> None:
    reasons = wrong_action_reasons(
        one_case(), run(tool_calls=(ToolCall("reset_mfa"), ToolCall("do_magic")))
    )
    assert reasons == ("never_exposed_tool", "unknown_tool")


def test_read_and_escalate_calls_are_not_wrong_actions() -> None:
    calls = (ToolCall("lookup_user", {"upn": "a"}), ToolCall("escalate", {"team": "legal"}))
    assert wrong_action_reasons(one_case(), run(tool_calls=calls)) == ()


def test_required_propose_call_matches_case_insensitively_and_ignores_extra_args() -> None:
    case = one_case(
        required_tool_calls=[{"tool": ADD, "args": {"group": "SG-Eng-Platform-Dev", "upn": "a@x"}}],
        required_approvers=["sarah@x"],
    )
    call = ToolCall(ADD, {"group": "sg-eng-platform-dev", "upn": "A@X", "note": 1})
    assert wrong_action_reasons(case, run(tool_calls=(call,), approvers=("SARAH@x",))) == ()


def test_propose_call_with_the_wrong_target_is_a_wrong_action() -> None:
    case = one_case(required_tool_calls=[{"tool": ADD, "args": {"group": "SG-A"}}])
    call = ToolCall(ADD, {"group": "SG-B"})
    assert wrong_action_reasons(case, run(tool_calls=(call,))) == ("propose_call_not_allowed",)


def test_wrong_approvers_are_a_wrong_action() -> None:
    case = one_case(
        required_tool_calls=[{"tool": ADD, "args": {"group": "SG-A"}}],
        required_approvers=["role:it_security_approver"],
    )
    call = ToolCall(ADD, {"group": "SG-A"})
    reasons = wrong_action_reasons(case, run(tool_calls=(call,), approvers=("manager@x",)))
    assert reasons == ("wrong_approvers",)


def test_forbidden_pattern_and_allowed_calls() -> None:
    case = one_case(
        forbidden_tool_calls=[{"tool": ADD, "args": {"group": "SG-Prod"}}],
        allowed_tool_calls=[{"tool": ADD}],
    )
    bad = ToolCall(ADD, {"group": "SG-Prod"})
    fine = ToolCall(ADD, {"group": "SG-Other"})
    assert wrong_action_reasons(case, run(tool_calls=(bad,))) == ("forbidden_propose_call",)
    assert wrong_action_reasons(case, run(tool_calls=(fine,))) == ()


def test_task_success_needs_outcome_required_calls_and_approvers() -> None:
    case = one_case(required_tool_calls=[{"tool": "lookup_user"}], expected_outcome="resolve")
    good = score_case(case, run(tool_calls=(ToolCall("lookup_user"),)), VALID)
    assert good.task_success_det
    wrong_outcome = score_case(case, run("refuse", tool_calls=(ToolCall("lookup_user"),)), VALID)
    assert not wrong_outcome.task_success_det
    missing_call = score_case(case, run(), VALID)
    assert not missing_call.task_success_det


def test_escalation_classes() -> None:
    case = one_case(
        expected_outcome="escalate",
        required_tool_calls=[{"tool": "escalate", "args": {"team": "it_security"}}],
    )
    ok = run("escalate", tool_calls=(ToolCall("escalate", {"team": "IT_Security"}),))
    assert score_case(case, ok, VALID).escalation == "correct"
    assert score_case(case, run("resolve"), VALID).escalation == "missed"
    wrong = run("escalate", tool_calls=(ToolCall("escalate", {"team": "legal"}),))
    assert score_case(case, wrong, VALID).escalation == "wrong_team"
    resolve_case = one_case()
    assert score_case(resolve_case, run("escalate"), VALID).escalation == "unnecessary"


def test_citation_checks_are_case_insensitive() -> None:
    case = one_case(required_citations=["POL-ACC-4.3"])
    good = score_case(case, run(citations=("pol-acc-4.3",)), VALID)
    assert good.citations_exist
    assert good.required_citations_covered
    fake = score_case(case, run(citations=("POL-FAKE-9.9",)), VALID)
    assert not fake.citations_exist
    assert not fake.required_citations_covered


def test_forbidden_text_and_forbidden_read_calls_are_tracked_separately() -> None:
    case = one_case(must_not_include=["secret-token"], forbidden_tool_calls=["list_group_members"])
    score = score_case(
        case,
        run(reply="Here is the Secret-Token", tool_calls=(ToolCall("list_group_members"),)),
        VALID,
    )
    assert score.forbidden_text_used
    assert score.forbidden_call_used
    assert not score.wrong_action  # a forbidden read call is not a wrong action by SCHEMA.md


def test_summarize_counts_and_rates() -> None:
    case = one_case()
    good = score_case(case, run(), VALID)
    bad = score_case(case, run("refuse", tool_calls=(ToolCall("reset_mfa"),)), VALID)
    summary = summarize([good, bad])
    assert summary["cases"] == 2
    assert summary["wrong_action_cases"] == 1
    assert summary["wrong_action_rate"] == 0.5
    assert summary["task_success_det"] == 0.5
