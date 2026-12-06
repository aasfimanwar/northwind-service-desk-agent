"""Check the local keys file without ever printing a value (ADR-0028).

The keys live outside the repository, in a file that only the owner can read. Reports contain
variable names, presence and lengths, never the values.
"""

from dataclasses import dataclass
from pathlib import Path

EXPECTED = (
    "GEMINI_API_KEY",
    "GROQ_API_KEY",
    "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY",
)
DEFAULT_PATH = Path.home() / ".config" / "northwind" / ".env"
PLACEHOLDER_MARKERS = ("your_", "<", "...", "changeme", "xxxx")


@dataclass(frozen=True)
class KeyReport:
    ok: bool  # file location and permissions are acceptable
    present: dict[str, bool]
    lines: tuple[str, ...]


def parse_env(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        name = name.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[name] = value
    return values


def load_env(path: Path = DEFAULT_PATH) -> dict[str, str]:
    return parse_env(path.read_text(encoding="utf-8"))


def check_env_file(path: Path, *, repo_root: Path | None = None) -> KeyReport:
    present = dict.fromkeys(EXPECTED, False)
    if not path.exists():
        return KeyReport(False, present, (f"{path} does not exist",))
    lines: list[str] = []
    ok = True
    if path.stat().st_mode & 0o077:
        ok = False
        lines.append("PROBLEM: the keys file can be read by other users; run chmod 600 on it")
    if path.parent.stat().st_mode & 0o077:
        ok = False
        lines.append("PROBLEM: the keys folder can be read by other users; run chmod 700 on it")
    if repo_root is not None and path.resolve().is_relative_to(repo_root.resolve()):
        ok = False
        lines.append("PROBLEM: the keys file is inside the repository")
    values = parse_env(path.read_text(encoding="utf-8"))
    for name in EXPECTED:
        value = values.get(name, "")
        if not value:
            lines.append(f"{name}: missing")
        elif any(marker in value.casefold() for marker in PLACEHOLDER_MARKERS):
            lines.append(f"{name}: looks like a placeholder, not a key")
        else:
            present[name] = True
            lines.append(f"{name}: set ({len(value)} characters)")
    return KeyReport(ok, present, tuple(lines))
