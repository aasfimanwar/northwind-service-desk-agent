"""Report which keys are present in the keys file, without printing any value.

Run: PYTHONPATH=src uv run python tools/check_keys.py
"""

import sys
from pathlib import Path

from northwind_agent.keys import DEFAULT_PATH, check_env_file

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    report = check_env_file(DEFAULT_PATH, repo_root=ROOT)
    print(f"keys file: {DEFAULT_PATH}")
    for line in report.lines:
        print(f"  {line}")
    print(f"location and permissions acceptable: {'yes' if report.ok else 'NO'}")
    models = report.present["GEMINI_API_KEY"] and report.present["GROQ_API_KEY"]
    traces = report.present["LANGFUSE_PUBLIC_KEY"] and report.present["LANGFUSE_SECRET_KEY"]
    print(f"model keys ready for the spike: {'yes' if models else 'no'}")
    print(f"Langfuse keys ready for traces: {'yes' if traces else 'no'}")
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
