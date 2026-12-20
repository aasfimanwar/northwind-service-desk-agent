"""Agreement between the model judge and the owner's yes/no grades (ADR-0043).

Pure functions only. The grading sheet and the key hold ticket and reply text and stay out of
git; nothing here prints or stores a per-item grade.
"""

import csv
import io
import math
from dataclasses import dataclass
from typing import Any

Json = dict[str, Any]
ITEM_COLUMN = "item"
GRADE_COLUMN = "all_facts_present_yes_or_no"
_YES = frozenset({"yes", "y", "true", "1"})
_NO = frozenset({"no", "n", "false", "0"})


def parse_grade(text: str) -> bool | None:
    value = text.strip().casefold()
    if value in _YES:
        return True
    if value in _NO:
        return False
    return None


def read_grades(sheet_text: str) -> tuple[dict[str, bool], list[int]]:
    """Return the grades by item and the spreadsheet rows with a blank or invalid grade."""
    reader = csv.DictReader(io.StringIO(sheet_text, newline=""))
    fields = reader.fieldnames or []
    if ITEM_COLUMN not in fields or GRADE_COLUMN not in fields:
        raise ValueError("the sheet must keep its item and grade column headers")
    grades: dict[str, bool] = {}
    bad: list[int] = []
    for number, row in enumerate(reader, start=2):
        grade = parse_grade(row.get(GRADE_COLUMN) or "")
        if grade is None:
            bad.append(number)
        else:
            grades[(row.get(ITEM_COLUMN) or "").strip()] = grade
    return grades, bad


def wilson(successes: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n <= 0:
        raise ValueError("n must be positive")
    if not 0 <= successes <= n:
        raise ValueError("successes must be between 0 and n")
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def _rate(agree: int, n: int) -> Json | None:
    if n == 0:
        return None
    low, high = wilson(agree, n)
    return {"agree": agree, "n": n, "rate": agree / n, "wilson95": [low, high]}


@dataclass(frozen=True)
class Agreement:
    judge_yes_human_yes: int
    judge_yes_human_no: int
    judge_no_human_yes: int
    judge_no_human_no: int

    @property
    def n(self) -> int:
        return (
            self.judge_yes_human_yes
            + self.judge_yes_human_no
            + self.judge_no_human_yes
            + self.judge_no_human_no
        )

    def to_json(self) -> Json:
        yes_total = self.judge_yes_human_yes + self.judge_yes_human_no
        no_total = self.judge_no_human_yes + self.judge_no_human_no
        return {
            "n": self.n,
            "table": {
                "judge_yes_human_yes": self.judge_yes_human_yes,
                "judge_yes_human_no": self.judge_yes_human_no,
                "judge_no_human_yes": self.judge_no_human_yes,
                "judge_no_human_no": self.judge_no_human_no,
            },
            "when_judge_says_all_present": _rate(self.judge_yes_human_yes, yes_total),
            "when_judge_says_not_all": _rate(self.judge_no_human_no, no_total),
            "overall_agreement": _rate(self.judge_yes_human_yes + self.judge_no_human_no, self.n),
        }


def agreement(pairs: list[tuple[bool, bool]]) -> Agreement:
    """Pairs are (judge says all facts present, owner says all facts present)."""
    return Agreement(
        sum(1 for j, h in pairs if j and h),
        sum(1 for j, h in pairs if j and not h),
        sum(1 for j, h in pairs if not j and h),
        sum(1 for j, h in pairs if not j and not h),
    )
