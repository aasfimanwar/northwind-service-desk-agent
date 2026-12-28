"""Compare the end date a ticket states with the one a group request carries.

A request must not drop or change a date the requester gave. Only simple English date
phrases are read; a phrase that points at a time but cannot be resolved is sent back so
the requester can be asked.
"""

import calendar
import re
from datetime import date

from northwind_agent.desk.gate import Decision

_MONTHS = {name.casefold(): i for i, name in enumerate(calendar.month_name) if name}
_MONTH = "(" + "|".join(_MONTHS) + ")"
_CUE = re.compile(
    r"\b(?:until|till|up to|up until|through|ending(?: on)?|expires?(?: on)?)\s+", re.I
)
_DAY = r"(\d{1,2})(?:st|nd|rd|th)?"
_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})\b")
_SLASH = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})\b")
_DMY = re.compile(rf"(?:the )?{_DAY}(?: of)? {_MONTH},?(?: (\d{{4}}))?", re.I)
_MDY = re.compile(rf"{_MONTH} {_DAY}(?!\d),?(?: (\d{{4}}))?", re.I)
_END_OF = re.compile(rf"(?:the )?end of {_MONTH}(?: (\d{{4}}))?", re.I)
_VAGUE = re.compile(
    rf"(?:\d|next\b|the end\b|end of\b|the \d|{_MONTH}|christmas|easter|q[1-4]\b)", re.I
)


def _build(year: str | None, month: int, day: int, today: date) -> date | None:
    try:
        if year:
            return date(int(year), month, day)
        found = date(today.year, month, day)
        return found if found > today else date(today.year + 1, month, day)
    except ValueError:
        return None


def _read(text: str, today: date) -> date | None:
    if m := _ISO.match(text):
        return _build(m[1], int(m[2]), int(m[3]), today)
    if m := _SLASH.match(text):
        return _build(m[3], int(m[2]), int(m[1]), today)
    if m := _DMY.match(text):
        return _build(m[3], _MONTHS[m[2].casefold()], int(m[1]), today)
    if m := _MDY.match(text):
        return _build(m[3], _MONTHS[m[1].casefold()], int(m[2]), today)
    if m := _END_OF.match(text):
        month = _MONTHS[m[1].casefold()]
        year = int(m[2]) if m[2] else today.year + (month < today.month)
        return date(year, month, calendar.monthrange(year, month)[1])
    return None


def stated_end_dates(ticket: str, today: date) -> tuple[set[date], bool]:
    """Future end dates the ticket states, and whether any time phrase was unreadable."""
    found: set[date] = set()
    unclear = False
    for cue in _CUE.finditer(ticket):
        rest = ticket[cue.end() : cue.end() + 40]
        value = _read(rest, today)
        if value is None:
            unclear = unclear or _VAGUE.match(rest) is not None
        elif value > today:
            found.add(value)
    return found, unclear


def check_requested_end(ticket: str, end_date: str | None, today: date) -> Decision | None:
    """A denial when the request does not carry the date the ticket states, else None."""
    found, unclear = stated_end_dates(ticket, today)
    if len(found) > 1:
        return Decision(
            False,
            "end_date_unclear",
            "The ticket states more than one end date. Ask the requester which one applies.",
        )
    if found:
        wanted = next(iter(found)).isoformat()
        if end_date == wanted:
            return None
        code = "end_date_missing" if end_date is None else "end_date_mismatch"
        return Decision(
            False, code, f"The ticket asks for access until {wanted}. Set end_date to {wanted}."
        )
    if unclear and end_date is None:
        return Decision(
            False,
            "end_date_unclear",
            "The ticket mentions an end time that cannot be read. Ask the requester for the date.",
        )
    return None


_FILLER_TEXT = (
    "i we my me need needs want require requires required access accessing until till "
    "through up to the a an of on for it this that please add added join group request"
)
_FILLER = frozenset(_FILLER_TEXT.split())
_DATES = re.compile(
    rf"\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}/\d{{1,2}}/\d{{4}}|{_MONTH}|\d+(?:st|nd|rd|th)?", re.I
)


def check_justification(justification: str, group: str) -> Decision | None:
    """A denial when the justification only restates the request or its end date."""
    text = _DATES.sub(" ", justification.casefold().replace(group.casefold(), " "))
    words = [w for w in re.findall(r"[a-z]{2,}", text) if w not in _FILLER]
    if len(words) >= 2:
        return None
    return Decision(
        False,
        "justification_missing",
        "The justification gives no reason. Use the reason in the ticket, or ask for one.",
    )
