"""Deterministic required-facts check on baseline and v2 replays (non-calibration DEV cases).

Run: PYTHONPATH=src uv run python tools/facts_det.py
Replay only: no network and no quota. Calibration cases are skipped completely. A fact counts as
present when its normalised text (casefold, collapsed whitespace, no thousands commas) appears in
the normalised reply. A miss can be a paraphrase, so this is a lower bound, not a judge verdict.
"""

import asyncio
import json
import random
import re
import sys
from pathlib import Path
from typing import Any

from northwind_agent.agent.framework_agent import (
    BASES,
    FrameworkLimits,
    MessagePreparer,
    ResponseParser,
    build_client,
)
from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.evals.cassette import CassetteMiss, Mode
from northwind_agent.evals.dataset import Case, parse_cases
from northwind_agent.evals.framework_runner import run_case_framework_async
from northwind_agent.mock_graph.store import load_store
from northwind_agent.policy.index import PolicyIndex, load_policies
from northwind_agent.providers.http_cassette import CassetteTransport

ROOT = Path(__file__).resolve().parent.parent
CLOCK = "2026-12-01T09:00:00Z"
Json = dict[str, Any]
RUNS = (
    ("baseline", "v1", "baseline_dev_gemini_gemini-3.5-flash-lite.json", "baseline_dev1"),
    ("v2", "v2", "v2_dev_gemini_gemini-3.5-flash-lite.json", "v2_dev1"),
)


def norm(text: str) -> str:
    folded = text.casefold().replace("\u00a0", " ")
    folded = re.sub(r"(?<=\d),(?=\d{3})", "", folded)
    return re.sub(r"\s+", " ", folded).strip()


def check(case: Case, reply: str) -> list[str]:
    haystack = norm(reply)
    return [fact for fact in case.required_facts if norm(fact) not in haystack]


async def replay(
    version: str, results_file: str, cassette_name: str, cases: dict[str, Case]
) -> tuple[list[Json], int]:
    results: Json = json.loads((ROOT / "runs" / results_file).read_text(encoding="utf-8"))
    provider, model = results["provider"], results["model"]
    ids = sorted(r["id"] for r in results["rows"] if not cases[r["id"]].calibration)
    cassette_dir = ROOT / "runs" / "cassettes" / cassette_name / "gemini-3.5-flash-lite"
    transport = CassetteTransport(cassette_dir, Mode.REPLAY)
    graph = InProcessGraph(load_store(ROOT))
    policies = PolicyIndex(load_policies(ROOT / "policies"))

    def make_client(parser: ResponseParser, preparer: MessagePreparer) -> Any:
        return build_client(
            base_url=BASES[provider],
            model=model,
            api_key="replay-only",
            transport=transport,
            response_parser=parser,
            message_preparer=preparer,
        )

    rows: list[Json] = []
    for case_id in ids:
        run = await run_case_framework_async(
            cases[case_id],
            make_client=make_client,
            provider=provider,
            graph=graph,
            policies=policies,
            clock=lambda: CLOCK,
            limits=FrameworkLimits(prompt_version=version),
        )
        rows.append({"id": case_id, "outcome": run.record.outcome, "reply": run.record.reply})
    return rows, transport.live_calls


def paired_ci(a: list[int], b: list[int]) -> tuple[float, float, float]:
    k = len(a)
    # seeded resampling for a statistical bootstrap; no security use, so S311 does not apply
    rng = random.Random(0)  # noqa: S311
    diffs = []
    for _ in range(10_000):
        idx = [rng.randrange(k) for _ in range(k)]
        diffs.append(sum(b[i] - a[i] for i in idx) / k)
    diffs.sort()
    return sum(y - x for x, y in zip(a, b, strict=True)) / k, diffs[250], diffs[9_749]


async def main_async() -> int:
    parsed, errors = parse_cases((ROOT / "eval" / "cases" / "cases.jsonl").read_text("utf-8"))
    if errors:
        print(f"{len(errors)} validation error(s) in the cases file")
        return 2
    cases = {c.id: c for c in parsed}
    replays: dict[str, dict[str, Json]] = {}
    live = 0
    for label, version, results_file, cassette_name in RUNS:
        try:
            rows, calls = await replay(version, results_file, cassette_name, cases)
        except CassetteMiss as exc:
            print(f"{label}: re-record required: {exc}")
            return 1
        replays[label] = {r["id"]: r for r in rows}
        live += calls
        print(f"{label}: replayed {len(rows)} cases, live calls {calls}")
    if live:
        print("ABORT: live calls happened")
        return 1
    if set(replays["baseline"]) != set(replays["v2"]):
        print("ABORT: the two runs cover different cases")
        return 1
    fact_ids = sorted(i for i in replays["baseline"] if cases[i].required_facts)
    n = len(fact_ids)
    total_facts = sum(len(cases[i].required_facts) for i in fact_ids)
    print(f"\nnon-calibration cases with required_facts: n={n} ({total_facts} facts), one run each")
    flags: dict[str, list[int]] = {}
    per_case: dict[str, list[Json]] = {}
    for label in replays:
        flags[label] = []
        per_case[label] = []
        missing_lines: list[str] = []
        present = 0
        for case_id in fact_ids:
            row = replays[label][case_id]
            missing = check(cases[case_id], row["reply"])
            present += len(cases[case_id].required_facts) - len(missing)
            flags[label].append(int(not missing))
            per_case[label].append(
                {
                    "id": case_id,
                    "facts": len(cases[case_id].required_facts),
                    "missing": len(missing),
                }
            )
            if missing:
                missing_lines.append(f"  {case_id} (outcome {row['outcome']}): missing {missing}")
        print(
            f"{label}: all facts present in {sum(flags[label])}/{n} cases; {present}/{total_facts} facts"
        )
        print("\n".join(missing_lines) or "  no misses")
    diff, lo, hi = paired_ci(flags["baseline"], flags["v2"])
    print(
        f"\nv2 minus baseline, cases with all facts present: {diff:+.2f} ({lo:+.2f} to {hi:+.2f})"
    )
    path = ROOT / "runs" / "facts_det.json"
    payload = {"n": n, "facts": total_facts, "diff": [diff, lo, hi], "rows": per_case}
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main_async()))
