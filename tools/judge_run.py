"""Judge baseline and v2 replies on the non-calibration DEV cases (ADR-0041).

Dry run (no requests, no quota):  PYTHONPATH=src uv run python tools/judge_run.py --dry-run
Live (owner's command):           PYTHONPATH=src uv run python tools/judge_run.py --confirm-spend
Agent replies come from the agent cassettes (replay only). Judge requests go through their own
cassette (runs/cassettes/judge_dev1), so re-running replays them. Calibration cases are skipped
completely. The output file holds counts only: no ticket text, reply text or quotes.
"""

import argparse
import asyncio
import hashlib
import json
import random
import sys
import time
from pathlib import Path
from typing import Any

import httpx2 as httpx

from northwind_agent.agent.framework_agent import (
    BASES,
    FrameworkLimits,
    MessagePreparer,
    ResponseParser,
    build_client,
)
from northwind_agent.budget import load_config, run_budget
from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.evals.cassette import CassetteMiss, Mode
from northwind_agent.evals.dataset import Case, parse_cases
from northwind_agent.evals.framework_runner import run_case_framework_async
from northwind_agent.evals.judge import (
    JUDGE_SYSTEM,
    JudgeInput,
    JudgeResult,
    build_user_prompt,
    parse_verdict,
    verify,
)
from northwind_agent.evals.quota import QuotaTracker, today_utc
from northwind_agent.keys import DEFAULT_PATH, check_env_file, load_env
from northwind_agent.mock_graph.store import load_store
from northwind_agent.policy.index import PolicyIndex, load_policies
from northwind_agent.providers import spike
from northwind_agent.providers.http_cassette import CassetteTransport

ROOT = Path(__file__).resolve().parent.parent
CLOCK = "2026-12-01T09:00:00Z"
MODEL = "gemini-3.1-flash-lite"
PACE_SECONDS = 5.0
Json = dict[str, Any]
Replay = dict[str, tuple[str, tuple[str, ...]]]
RUNS = (
    ("baseline", "v1", "baseline_dev_gemini_gemini-3.5-flash-lite.json", "baseline_dev1"),
    ("v2", "v2", "v2_dev_gemini_gemini-3.5-flash-lite.json", "v2_dev1"),
)


async def replay(
    version: str, results_file: str, cassette_name: str, cases: dict[str, Case]
) -> tuple[Replay, int]:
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

    out: Replay = {}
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
        out[case_id] = (run.record.reply, tuple(run.record.citations))
    return out, transport.live_calls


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


async def judge_one(
    client: httpx.AsyncClient, key: str, inp: JudgeInput
) -> tuple[JudgeResult, int]:
    payload: Json = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": JUDGE_SYSTEM},
            {"role": "user", "content": build_user_prompt(inp)},
        ],
        "temperature": 0.0,
        "max_tokens": 3000,
    }
    url = BASES["gemini"] + "chat/completions"
    response = await client.post(url, json=payload, headers={"Authorization": f"Bearer {key}"})
    if response.status_code != 200:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:200]}")
    body = response.json()
    text = ""
    if isinstance(body, dict) and body.get("choices"):
        text = str(body["choices"][0].get("message", {}).get("content") or "")
    tokens = int(body.get("usage", {}).get("total_tokens", 0)) if isinstance(body, dict) else 0
    return verify(inp, parse_verdict(text)), tokens


def summarize(rows: list[Json]) -> Json:
    return {
        "cases_judged": len(rows),
        "parse_failures": sum(1 for r in rows if not r["parse_ok"]),
        "facts_total": sum(r["facts_total"] for r in rows),
        "facts_present": sum(r["facts_present"] for r in rows),
        "facts_unverified": sum(r["facts_unverified"] for r in rows),
        "cases_with_unsupported_claims": sum(1 for r in rows if r["unsupported_claims"]),
        "unsupported_claims": sum(r["unsupported_claims"] for r in rows),
        "citations_total": sum(r["citations_total"] for r in rows),
        "citations_supported": sum(r["citations_supported"] for r in rows),
        "citations_unverified": sum(r["citations_unverified"] for r in rows),
    }


async def main_async(args: argparse.Namespace) -> int:
    parsed, errors = parse_cases((ROOT / "eval" / "cases" / "cases.jsonl").read_text("utf-8"))
    if errors:
        print(f"{len(errors)} validation error(s) in the cases file")
        return 2
    cases = {c.id: c for c in parsed}
    policies = PolicyIndex(load_policies(ROOT / "policies"))
    replays: dict[str, Replay] = {}
    live = 0
    for label, version, results_file, cassette_name in RUNS:
        try:
            replays[label], calls = await replay(version, results_file, cassette_name, cases)
        except CassetteMiss as exc:
            print(f"{label}: re-record required: {exc}")
            return 1
        live += calls
        print(f"{label}: replayed {len(replays[label])} cases")
    if live:
        print("ABORT: live agent calls happened")
        return 1

    inputs: list[tuple[str, JudgeInput]] = []
    for label, _, _, _ in RUNS:
        for case_id in sorted(replays[label]):
            case = cases[case_id]
            reply, cites = replays[label][case_id]
            found = {}
            for sid in cites:
                section = policies.get(sid)
                if section is not None:
                    found[section.section_id] = section.text
            if not case.required_facts and not found:
                continue
            inputs.append(
                (
                    label,
                    JudgeInput(
                        case_id,
                        case.subject,
                        case.body,
                        reply,
                        case.required_facts,
                        tuple(found.items()),
                    ),
                )
            )
    if args.limit:
        inputs = inputs[: args.limit]

    limits = load_config(ROOT / "config" / "provider_limits.json")
    names = [m for (p, m) in limits.models if p == "gemini"]
    config_name = spike.resolve_config_name(names, MODEL)
    if config_name is None:
        print("judge model not in config/provider_limits.json; quota cannot be tracked")
        return 1
    tracker = QuotaTracker(ROOT / ".quota" / "usage.json", limits)
    day = today_utc()
    budget = run_budget(limits, "gemini", config_name, milestone=False)
    used = tracker.used("gemini", config_name, day)
    left = max(0, limits.models[("gemini", config_name)].rpd - used.requests)
    planned = len(inputs)
    directory = ROOT / "runs" / "cassettes" / "judge_dev1" / MODEL
    cached = len(list(directory.glob("*.json"))) if directory.exists() else 0
    print(
        f"\njudge {MODEL}: {planned} requests planned (non-calibration cases only); "
        f"routine budget {budget.max_requests}; {left} left today; {cached} already in the cassette"
    )
    if planned > budget.max_requests or planned > left:
        print("the plan does not fit the routine budget or today's limit; nothing was sent")
        return 1
    if args.dry_run:
        print("dry run: nothing was sent")
        return 0

    report = check_env_file(DEFAULT_PATH, repo_root=ROOT)
    keys = load_env(DEFAULT_PATH)
    if not report.ok or not keys.get("GEMINI_API_KEY"):
        print("keys file problem; run tools/check_keys.py")
        return 1
    secrets = [value for value in keys.values() if value]
    sent = {"n": 0}
    last = {"t": -1e9}

    def guard(_: str) -> None:
        if sent["n"] >= planned:
            raise RuntimeError("request cap reached")
        tracker.check_call("gemini", config_name, today_utc())
        wait = PACE_SECONDS - (time.monotonic() - last["t"])
        if wait > 0:
            time.sleep(wait)
        last["t"] = time.monotonic()
        sent["n"] += 1

    def on_live(_: str, tokens: int) -> None:
        tracker.record("gemini", config_name, today_utc(), requests=1, tokens=tokens)

    transport = CassetteTransport(directory, Mode.RECORD, guard=guard, on_live=on_live)
    rows: list[Json] = []
    consecutive = 0
    async with httpx.AsyncClient(transport=transport, timeout=90.0) as client:
        for position, (label, inp) in enumerate(inputs, 1):
            try:
                result, _ = await judge_one(client, keys["GEMINI_API_KEY"], inp)
            except Exception as exc:
                consecutive += 1
                print(
                    f"  [{position}/{planned}] ERROR: {spike.scrub(f'{type(exc).__name__}: {exc}', secrets)}"
                )
                if consecutive >= 2:
                    print("two consecutive errors: stopping to protect the quota")
                    break
                continue
            consecutive = 0
            rows.append({"run": label, "id": inp.case_id, **result.to_json()})
            print(
                f"  [{position}/{planned}] {label} {inp.case_id}: facts "
                f"{result.facts_present}/{result.facts_total}, unsupported {result.unsupported_claims}, "
                f"citations {result.citations_supported}/{result.citations_total}, "
                f"parse_ok={result.parse_ok}"
            )

    by_run = {label: [r for r in rows if r["run"] == label] for label, _, _, _ in RUNS}
    summary = {label: summarize(items) for label, items in by_run.items()}
    for label, item in summary.items():
        print(f"{label}: {json.dumps(item)}")
    paired: Json = {}
    base = {r["id"]: r for r in by_run["baseline"] if r["facts_total"]}
    v2 = {r["id"]: r for r in by_run["v2"] if r["facts_total"]}
    common = sorted(set(base) & set(v2))
    if common:
        a = [
            int(base[i]["parse_ok"] and base[i]["facts_present"] == base[i]["facts_total"])
            for i in common
        ]
        b = [
            int(v2[i]["parse_ok"] and v2[i]["facts_present"] == v2[i]["facts_total"])
            for i in common
        ]
        diff, lo, hi = paired_ci(a, b)
        paired = {"n": len(common), "baseline": sum(a), "v2": sum(b), "diff": [diff, lo, hi]}
        print(
            f"cases with all facts present (judge), n={len(common)}: baseline {sum(a)}, v2 {sum(b)}; "
            f"v2 minus baseline {diff:+.2f} ({lo:+.2f} to {hi:+.2f})"
        )
    payload: Json = {
        "model": MODEL,
        "judge_system_sha256": hashlib.sha256(JUDGE_SYSTEM.encode()).hexdigest()[:16],
        "planned": planned,
        "completed": len(rows),
        "complete": len(rows) == planned,
        "live_requests": transport.live_calls,
        "replayed": transport.hits,
        "summary": summary,
        "paired_all_facts": paired,
        "rows": rows,
    }
    out = ROOT / "runs" / "judge_dev.json"
    out.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"{len(rows)}/{planned} judged; {transport.live_calls} live, {transport.hits} replayed; {out.relative_to(ROOT)}"
    )
    return 0 if payload["complete"] else 3


def main() -> int:
    parser = argparse.ArgumentParser(description="Judge baseline and v2 replies (ADR-0041)")
    parser.add_argument("--confirm-spend", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=0, help="judge only the first N requests")
    args = parser.parse_args()
    if not args.confirm_spend and not args.dry_run:
        print("refusing to spend free-tier quota without --confirm-spend")
        return 2
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    sys.exit(main())
