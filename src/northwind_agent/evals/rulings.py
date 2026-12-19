"""Owner-level rulings that widen the accepted outcome of a case (ADR-0040).

The rulings live in their own file so that eval/cases/cases.jsonl stays byte-identical. The
strict outcome match keeps using the original label; the lenient one also accepts the ruling.
A ruling for a calibration case is refused, because calibration labels stay blind.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path

from northwind_agent.evals.dataset import OUTCOMES, Case


def load_rulings(path: Path) -> dict[str, tuple[str, ...]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("the rulings file must hold an object keyed by case id")
    rulings: dict[str, tuple[str, ...]] = {}
    for case_id, entry in data.items():
        if not isinstance(entry, dict):
            raise ValueError(f"the ruling for {case_id} must be an object")
        extra = entry.get("also_accepted")
        reason = entry.get("reason")
        if not isinstance(extra, list) or not extra:
            raise ValueError(f"the ruling for {case_id} needs a list in also_accepted")
        if not all(isinstance(item, str) and item in OUTCOMES for item in extra):
            raise ValueError(f"the ruling for {case_id} names an outcome outside the vocabulary")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError(f"the ruling for {case_id} needs a recorded reason")
        rulings[str(case_id)] = tuple(extra)
    return rulings


def apply_rulings(cases: Sequence[Case], rulings: Mapping[str, tuple[str, ...]]) -> list[Case]:
    by_id = {case.id: case for case in cases}
    for case_id in rulings:
        if case_id not in by_id:
            raise ValueError(f"a ruling names the unknown case {case_id}")
        if by_id[case_id].calibration:
            raise ValueError(f"a ruling may not name the calibration case {case_id}")
    return [
        replace(case, also_accepted_outcomes=rulings[case.id]) if case.id in rulings else case
        for case in cases
    ]
