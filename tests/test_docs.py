import re
from pathlib import Path

import pytest

from northwind_agent.evals.dataset import PROPOSE_TOOLS, READ_TOOLS

ROOT = Path(__file__).resolve().parent.parent
DOCS = ("DESIGN_NOTE.md", "GOVERNANCE.md", "PLATFORM_MAPPING.md")
VERIFIED = "Verified against Microsoft documentation on 2026-12-05"


def read(name: str) -> str:
    return (ROOT / "docs" / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("tool", sorted(READ_TOOLS | PROPOSE_TOOLS))
def test_design_note_covers_every_tool(tool: str) -> None:
    assert f"`{tool}`" in read("DESIGN_NOTE.md")


@pytest.mark.parametrize("name", DOCS)
def test_every_adr_mentioned_in_the_docs_exists(name: str) -> None:
    decisions = (ROOT / "DECISIONS.md").read_text(encoding="utf-8")
    for adr in sorted(set(re.findall(r"ADR-\d{4}", read(name)))):
        assert re.search(rf"^#+ {adr}\b", decisions, re.MULTILINE), adr


@pytest.mark.parametrize("name", DOCS)
def test_docs_state_their_verification_date_and_accepted_status(name: str) -> None:
    text = read(name)
    assert VERIFIED in text
    assert "Status: accepted by the owner on 24 December 2026 (ADR-0045)." in text
