"""A deliberately small OData $filter subset for the mock Graph server.

Supported: ``prop eq 'value'`` and ``startswith(prop,'value')``, joined with ``and``.
Comparison is case-insensitive. Anything else is rejected with FilterError so the mock
never silently ignores a filter.
"""

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any


class FilterError(ValueError):
    """Raised when a $filter expression is outside the supported subset."""


@dataclass(frozen=True)
class Clause:
    prop: str
    op: str
    value: str


_CLAUSE = re.compile(
    r"\s*(?:(?P<eq_prop>\w+)\s+eq\s+'(?P<eq_val>(?:[^']|'')*)'"
    r"|startswith\(\s*(?P<sw_prop>\w+)\s*,\s*'(?P<sw_val>(?:[^']|'')*)'\s*\))\s*"
)
_AND = re.compile(r"and\s+", re.IGNORECASE)


def parse_filter(expr: str, allowed: Collection[str]) -> list[Clause]:
    clauses: list[Clause] = []
    pos = 0
    while True:
        match = _CLAUSE.match(expr, pos)
        if match is None:
            raise FilterError(f"Unsupported $filter expression: {expr!r}")
        if match["eq_prop"] is not None:
            prop, op, raw = match["eq_prop"], "eq", match["eq_val"]
        else:
            prop, op, raw = match["sw_prop"], "startswith", match["sw_val"]
        if prop not in allowed:
            raise FilterError(f"Property '{prop}' is not supported in $filter for this resource.")
        clauses.append(Clause(prop, op, raw.replace("''", "'")))
        pos = match.end()
        if pos == len(expr):
            return clauses
        joiner = _AND.match(expr, pos)
        if joiner is None:
            raise FilterError(f"Unsupported $filter expression: {expr!r}")
        pos = joiner.end()


def matches(record: Mapping[str, Any], clauses: list[Clause], field_map: Mapping[str, str]) -> bool:
    """True when the record satisfies every clause. field_map maps Graph names to record keys."""
    for clause in clauses:
        raw = record.get(field_map[clause.prop])
        actual = "" if raw is None else str(raw).casefold()
        wanted = clause.value.casefold()
        if clause.op == "eq":
            if actual != wanted:
                return False
        elif not actual.startswith(wanted):
            return False
    return True
