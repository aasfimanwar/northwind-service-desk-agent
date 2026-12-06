import os
from pathlib import Path

from northwind_agent.keys import check_env_file, parse_env

SAMPLE = "\n".join(
    [
        "# comment",
        "GEMINI_API_KEY=fake-gemini-value-1234",
        'GROQ_API_KEY="fake-groq-value-5678"',
        "export LANGFUSE_PUBLIC_KEY=pk-lf-fake",
        "LANGFUSE_SECRET_KEY=your_secret_here",
        "",
    ]
)


def make_file(directory: Path, text: str, *, file_mode: int = 0o600, dir_mode: int = 0o700) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    os.chmod(directory, dir_mode)
    path = directory / ".env"
    path.write_text(text, encoding="utf-8")
    os.chmod(path, file_mode)
    return path


def test_parse_env_handles_comments_quotes_and_export() -> None:
    values = parse_env(SAMPLE)
    assert values["GROQ_API_KEY"] == "fake-groq-value-5678"
    assert values["LANGFUSE_PUBLIC_KEY"] == "pk-lf-fake"
    assert "# comment" not in values


def test_report_shows_presence_and_lengths_but_never_values(tmp_path: Path) -> None:
    path = make_file(tmp_path / "keys", SAMPLE)
    report = check_env_file(path)
    text = "\n".join(report.lines)
    assert report.ok
    assert report.present == {
        "GEMINI_API_KEY": True,
        "GROQ_API_KEY": True,
        "LANGFUSE_PUBLIC_KEY": True,
        "LANGFUSE_SECRET_KEY": False,
    }
    assert "set (" in text
    assert "placeholder" in text
    for value in ("fake-gemini-value-1234", "fake-groq-value-5678", "pk-lf-fake"):
        assert value not in text


def test_loose_permissions_and_a_location_inside_the_repo_are_problems(tmp_path: Path) -> None:
    loose_file = make_file(tmp_path / "a", SAMPLE, file_mode=0o644)
    assert not check_env_file(loose_file).ok
    loose_dir = make_file(tmp_path / "b", SAMPLE, dir_mode=0o755)
    assert not check_env_file(loose_dir).ok
    inside = make_file(tmp_path / "repo" / "keys", SAMPLE)
    assert not check_env_file(inside, repo_root=tmp_path / "repo").ok
    assert check_env_file(inside, repo_root=tmp_path / "elsewhere").ok


def test_a_missing_file_is_reported(tmp_path: Path) -> None:
    report = check_env_file(tmp_path / "nope" / ".env")
    assert not report.ok
    assert not any(report.present.values())
