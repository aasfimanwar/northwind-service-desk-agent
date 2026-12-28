from datetime import date

import pytest

from northwind_agent.desk.end_dates import (
    check_justification,
    check_requested_end,
    stated_end_dates,
)

TODAY = date(2026, 12, 1)


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [
        ("until 31 March 2027", date(2027, 3, 31)),
        ("until 31st of March", date(2027, 3, 31)),
        ("till March 31, 2027", date(2027, 3, 31)),
        ("through 2027-03-31", date(2027, 3, 31)),
        ("up to 31/03/2027", date(2027, 3, 31)),
        ("until the end of March", date(2027, 3, 31)),
    ],
)
def test_reads_common_date_phrases(phrase: str, expected: date) -> None:
    assert stated_end_dates(f"I need access {phrase}.", TODAY) == ({expected}, False)


@pytest.mark.parametrize(
    ("ticket", "end_date", "code"),
    [
        ("access until 31 March 2027", None, "end_date_missing"),
        ("access until 31 March 2027", "2027-06-30", "end_date_mismatch"),
        ("access until next Friday", None, "end_date_unclear"),
        ("until 1 May 2027 or until 1 June 2027", "2027-05-01", "end_date_unclear"),
    ],
)
def test_refuses_a_request_that_loses_the_date(
    ticket: str, end_date: str | None, code: str
) -> None:
    decision = check_requested_end(ticket, end_date, TODAY)
    assert decision is not None
    assert decision.code == code


@pytest.mark.parametrize(
    ("ticket", "end_date"),
    [
        ("access until 31 March 2027", "2027-03-31"),
        ("please add me to the group", None),
        ("I cannot work until I get access", None),
        ("my old access ran until 1 May 2020", None),
    ],
)
def test_allows_requests_that_keep_the_date(ticket: str, end_date: str | None) -> None:
    assert check_requested_end(ticket, end_date, TODAY) is None


@pytest.mark.parametrize(
    ("text", "refused"),
    [
        ("I need access until 2027-05-14.", True),
        ("Access to the SG-Eng-Platform-Dev group", True),
        ("Joining the platform team for the release", False),
    ],
)
def test_a_justification_must_give_a_reason(text: str, refused: bool) -> None:
    decision = check_justification(text, "SG-Eng-Platform-Dev")
    assert (decision is not None) is refused
