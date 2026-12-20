"""Build the owner's grading sheet for the model judge (ADR-0043).

Local only: replays recorded agent replies, no network, no quota, nothing is sent anywhere.
    PYTHONPATH=src uv run python tools/judge_calibration_make.py
Writes two files under runs/judge_calibration/ (ignored by git): grading_sheet.csv for the
owner and key.json with the hidden judge verdicts. Prints counts only, never ticket or reply
text. It refuses to overwrite an existing sheet, so graded work is never lost.
"""

import asyncio
import csv
import json
import random
import sys
from pathlib import Path
from typing import Any

import judge_run

from northwind_agent.evals.calibration import GRADE_COLUMN, ITEM_COLUMN
from northwind_agent.evals.cassette import CassetteMiss
from northwind_agent.evals.dataset import parse_cases

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "runs" / "judge_calibration"
SEED = "northwind-judge-calibration-v1"
PER_STRATUM = 10
Json = dict[str, Any]


def all_present(row: Json) -> bool:
    return bool(row["parse_ok"]) and row["facts_present"] == row["facts_total"]


async def main_async() -> int:
    sheet = OUT / "grading_sheet.csv"
    if sheet.exists():
        print("a grading sheet already exists; not overwriting it")
        return 1
    parsed, errors = parse_cases((ROOT / "eval" / "cases" / "cases.jsonl").read_text("utf-8"))
    if errors:
        print(f"{len(errors)} validation error(s) in the cases file")
        return 2
    cases = {c.id: c for c in parsed}
    judged: Json = json.loads((ROOT / "runs" / "judge_dev.json").read_text(encoding="utf-8"))
    verdicts: dict[tuple[str, str], Json] = {}
    for row in judged["rows"]:
        if row["facts_total"]:
            verdicts[(row["run"], row["id"])] = row
    if any(cases[case_id].calibration for _, case_id in verdicts):
        print("ABORT: a calibration case is among the judged rows")
        return 1

    replies: dict[str, judge_run.Replay] = {}
    live = 0
    for label, version, results_file, cassette_name in judge_run.RUNS:
        try:
            replies[label], calls = await judge_run.replay(
                version, results_file, cassette_name, cases
            )
        except CassetteMiss as exc:
            print(f"{label}: re-record required: {exc}")
            return 1
        live += calls
    if live:
        print("ABORT: live agent calls happened")
        return 1
    missing = [key for key in verdicts if key[1] not in replies[key[0]]]
    if missing:
        print(f"ABORT: {len(missing)} judged replies were not replayed")
        return 1

    keys = sorted(verdicts)
    yes = [k for k in keys if all_present(verdicts[k])]
    no = [k for k in keys if not all_present(verdicts[k])]
    rng = random.Random(SEED)  # noqa: S311  (seeded sampling, no security use)
    chosen = rng.sample(yes, min(PER_STRATUM, len(yes)))
    chosen += rng.sample(no, min(PER_STRATUM, len(no)))
    rng.shuffle(chosen)

    OUT.mkdir(parents=True, exist_ok=True)
    key_items: list[Json] = []
    header = [
        ITEM_COLUMN,
        "ticket_subject",
        "ticket_body",
        "reply",
        "required_facts",
        GRADE_COLUMN,
    ]
    with sheet.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        for number, (label, case_id) in enumerate(chosen, 1):
            item = f"G{number:02d}"
            case = cases[case_id]
            row = verdicts[(label, case_id)]
            facts = "\n".join(f"- {fact}" for fact in case.required_facts)
            writer.writerow([item, case.subject, case.body, replies[label][case_id][0], facts, ""])
            key_items.append(
                {
                    "item": item,
                    "run": label,
                    "id": case_id,
                    "judge_all_present": all_present(row),
                    "facts_present": row["facts_present"],
                    "facts_total": row["facts_total"],
                }
            )
    payload = {"seed": SEED, "per_stratum": PER_STRATUM, "items": key_items}
    (OUT / "key.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"judged replies with required facts: {len(keys)}")
    print(f"judge said all present: {len(yes)}; judge said not all: {len(no)}")
    print(f"sampled: {len(chosen)} (seed {SEED}); 0 live requests")
    print(f"wrote {sheet.relative_to(ROOT)} and the hidden key (not shown)")
    return 0


def main() -> int:
    return asyncio.run(main_async())


if __name__ == "__main__":
    sys.exit(main())
