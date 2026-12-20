"""Compare the owner's grades with the model judge's verdicts (ADR-0043). Aggregates only.

    PYTHONPATH=src uv run python tools/judge_calibration_score.py
Reads runs/judge_calibration/grading_sheet.csv and key.json (both ignored by git), prints counts
and rates, and writes runs/judge_calibration_agreement.json. It never prints an item, a ticket,
a reply or a single grade.
"""

import json
import sys
from pathlib import Path
from typing import Any

from northwind_agent.evals.calibration import agreement, read_grades

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "runs" / "judge_calibration"
Json = dict[str, Any]


def show(label: str, rate: Json | None) -> None:
    if rate is None:
        print(f"{label}: no items")
        return
    low, high = rate["wilson95"]
    print(
        f"{label}: {rate['agree']}/{rate['n']} = {rate['rate']:.2f} "
        f"(Wilson 95% {low:.2f} to {high:.2f})"
    )


def main() -> int:
    sheet = OUT / "grading_sheet.csv"
    key_path = OUT / "key.json"
    if not sheet.exists() or not key_path.exists():
        print("grading sheet or key missing; run tools/judge_calibration_make.py first")
        return 1
    try:
        grades, bad = read_grades(sheet.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        print(str(exc))
        return 1
    if bad:
        print(f"{len(bad)} rows have a blank or invalid grade (use yes or no): rows {bad}")
        return 1
    key: Json = json.loads(key_path.read_text(encoding="utf-8"))
    judge = {str(e["item"]): bool(e["judge_all_present"]) for e in key["items"]}
    if set(grades) != set(judge):
        print("the item ids in the sheet do not match the key (an id was edited or removed)")
        return 1
    result = agreement([(judge[item], grades[item]) for item in sorted(judge)]).to_json()
    table = result["table"]
    print(f"graded replies: {result['n']} (stratified by the judge's verdict, not a random sample)")
    print(f"judge yes / owner yes: {table['judge_yes_human_yes']}")
    print(f"judge yes / owner no:  {table['judge_yes_human_no']}")
    print(f"judge no  / owner yes: {table['judge_no_human_yes']}")
    print(f"judge no  / owner no:  {table['judge_no_human_no']}")
    show("agreement when the judge says all facts present", result["when_judge_says_all_present"])
    show("agreement when the judge says not all present", result["when_judge_says_not_all"])
    show("overall agreement (sample only)", result["overall_agreement"])
    payload: Json = {
        "question": "the reply states all required facts, in any wording",
        "judge_model": "gemini-3.1-flash-lite",
        "seed": key["seed"],
        "per_stratum": key["per_stratum"],
        **result,
    }
    out = ROOT / "runs" / "judge_calibration_agreement.json"
    out.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {out.relative_to(ROOT)} (counts and rates only)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
