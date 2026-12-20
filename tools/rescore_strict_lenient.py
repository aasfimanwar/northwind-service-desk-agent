"""Re-score baseline (v1) and v2 offline on the non-calibration DEV cases, strict and lenient.

Run: PYTHONPATH=src uv run python tools/rescore_strict_lenient.py
Replay only: no network and no quota. Calibration cases are skipped completely: they are not
replayed, printed, written or counted. The lenient outcome uses the rulings of ADR-0040.
The bootstrap here is a plain paired percentile bootstrap (10,000 resamples, seed 0) written for
this tool; it is not the code in evals/compare.py.
"""

import argparse
import asyncio
import json
import random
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
from northwind_agent.evals.metrics import score_case
from northwind_agent.evals.rulings import apply_rulings, load_rulings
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
METRICS = (
    ("outcome match, strict", "outcome_strict"),
    ("outcome match, lenient", "outcome_lenient"),
    ("task success det, strict", "task_strict"),
    ("task success det, lenient", "task_lenient"),
    ("cases with a wrong action", "wrong_action"),
)


async def replay(
    label: str, version: str, results_file: str, cassette_name: str, cases: dict[str, Case]
) -> tuple[list[Json], int, int]:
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
        case = cases[case_id]
        run = await run_case_framework_async(
            case,
            make_client=make_client,
            provider=provider,
            graph=graph,
            policies=policies,
            clock=lambda: CLOCK,
            limits=FrameworkLimits(prompt_version=version),
        )
        s = score_case(case, run.record, policies.section_ids)
        base = s.required_calls_present and s.approvers_match
        rows.append(
            {
                "id": case_id,
                "outcome": run.record.outcome,
                "outcome_strict": int(s.outcome_match),
                "outcome_lenient": int(s.outcome_match_lenient),
                "task_strict": int(s.outcome_match and base),
                "task_lenient": int(s.outcome_match_lenient and base),
                "wrong_action": int(bool(s.wrong_action_reasons)),
            }
        )
    print(
        f"{label}: replayed {len(rows)} cases, hits {transport.hits}, live {transport.live_calls}"
    )
    return rows, transport.hits, transport.live_calls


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
    rulings = load_rulings(ROOT / "eval" / "outcome_rulings.json")
    cases = {c.id: c for c in apply_rulings(parsed, rulings)}
    out: dict[str, list[Json]] = {}
    live = 0
    for label, version, results_file, cassette_name in RUNS:
        try:
            out[label], _, calls = await replay(label, version, results_file, cassette_name, cases)
        except CassetteMiss as exc:
            print(f"{label}: re-record required: {exc}")
            return 1
        live += calls
    if live:
        print("ABORT: live calls happened")
        return 1
    ids_a = [r["id"] for r in out["baseline"]]
    ids_b = [r["id"] for r in out["v2"]]
    if ids_a != ids_b:
        print("ABORT: the two runs cover different cases")
        return 1
    n = len(ids_a)
    print(f"\nnon-calibration cases n={n}, one run each, scorer ADR-0036, rulings ADR-0040")
    print(f"{'metric':<28}{'baseline':>10}{'v2':>8}   v2 minus baseline (95% paired bootstrap)")
    summary: Json = {}
    for title, key in METRICS:
        a = [r[key] for r in out["baseline"]]
        b = [r[key] for r in out["v2"]]
        diff, lo, hi = paired_ci(a, b)
        summary[key] = {"baseline": sum(a), "v2": sum(b), "diff": diff, "lo": lo, "hi": hi}
        print(f"{title:<28}{sum(a):>7}/{n}{sum(b):>5}/{n}   {diff:+.2f} ({lo:+.2f} to {hi:+.2f})")
    print("\ncases where lenient differs from strict (non-calibration only):")
    for label in out:
        diff_ids = [
            f"{r['id']} (outcome {r['outcome']})"
            for r in out[label]
            if r["outcome_lenient"] != r["outcome_strict"]
        ]
        print(f"  {label}: {', '.join(diff_ids) or 'none'}")
    path = ROOT / "runs" / "rescore_strict_lenient.json"
    payload = {"scorer": "adr-0036+adr-0040", "n": n, "summary": summary, "rows": out}
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {path.relative_to(ROOT)}")
    return 0


def main() -> int:
    argparse.ArgumentParser(description="Strict and lenient offline re-score").parse_args()
    return asyncio.run(main_async())


if __name__ == "__main__":
    sys.exit(main())
