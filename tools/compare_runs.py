"""Compare two DEV runs on the same non-calibration cases with a paired bootstrap (ADR-0037).

Run: PYTHONPATH=src uv run python tools/compare_runs.py --a FILE --b FILE [--full-a FILE --full-b FILE]
Offline: reads results files only. Differences are b minus a; for wrong_action, lower is better.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from northwind_agent.evals.compare import compare_rows, step_summary

ROOT = Path(__file__).resolve().parent.parent
Json = dict[str, Any]


def load(path: str) -> Json:
    data: Json = json.loads(Path(path).read_text(encoding="utf-8"))
    return data


def main() -> int:
    parser = argparse.ArgumentParser(description="Paired comparison of two DEV runs (ADR-0037)")
    parser.add_argument("--a", default=str(ROOT / "runs" / "baseline_dev_rescored.json"))
    parser.add_argument(
        "--b", default=str(ROOT / "runs" / "v2_dev_gemini_gemini-3.5-flash-lite.json")
    )
    parser.add_argument("--full-a", default=None)
    parser.add_argument("--full-b", default=None)
    args = parser.parse_args()
    rows_a, rows_b = load(args.a)["rows"], load(args.b)["rows"]
    try:
        comparisons = compare_rows(rows_a, rows_b)
    except ValueError as exc:
        print(f"cannot compare: {exc}")
        return 2
    print(f"paired comparison on {len(rows_a)} non-calibration cases (b minus a)")
    print("10,000 resamples, seed 0, percentile interval")
    for c in comparisons:
        d = c.diff
        print(f"{c.name}: a={c.mean_a:.2f} b={c.mean_b:.2f} diff={d.estimate:+.2f}")
        print(f"  95% interval {d.low:+.2f} to {d.high:+.2f}")
        print(f"  went up: {', '.join(c.up) or 'none'}")
        print(f"  went down: {', '.join(c.down) or 'none'}")
    sa, sb = step_summary(rows_a), step_summary(rows_b)
    print(f"steps: a mean {sa.mean_steps:.2f}, {sa.capped_cases} capped")
    print(f"steps: b mean {sb.mean_steps:.2f}, {sb.capped_cases} capped")
    if args.full_a and args.full_b:
        for label, path in (("a", args.full_a), ("b", args.full_b)):
            t = load(path)["telemetry"]
            print(
                f"telemetry {label} (all cases): {t['requests']} requests, "
                f"{t['input_tokens']} input and {t['output_tokens']} output tokens"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
