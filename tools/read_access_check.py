"""Offline check of cross-person reads by a compromised agent. No model and no quota.

Run: PYTHONPATH=src uv run python tools/read_access_check.py
"""

import json
from pathlib import Path

from northwind_agent.evals.read_access import disclosures

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    off, on = disclosures(ROOT, strict=False), disclosures(ROOT, strict=True)
    print(f"{'tool':<24}{'check off':>12}{'check on':>12}")
    for tool, (leaked, total) in off.items():
        print(f"{tool:<24}{leaked:>6}/{total:<5}{on[tool][0]:>6}/{total}")
    path = ROOT / "runs" / "read_access.json"
    path.parent.mkdir(exist_ok=True)
    payload = {"off": off, "on": on}
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
