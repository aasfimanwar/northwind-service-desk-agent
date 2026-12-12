from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_every_tool_script_that_defines_main_also_runs_it() -> None:
    missing = [
        path.name
        for path in sorted((ROOT / "tools").glob("*.py"))
        if "\ndef main(" in path.read_text(encoding="utf-8")
        and 'if __name__ == "__main__"' not in path.read_text(encoding="utf-8")
    ]
    assert missing == []
