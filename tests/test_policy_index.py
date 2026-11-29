from pathlib import Path

import pytest

from northwind_agent.policy.index import PolicyIndex, load_policies, parse_policy

ROOT = Path(__file__).resolve().parent.parent
POLICIES = ROOT / "policies"

DOC = """# POL-XYZ: Example Policy

- Version: 2.0
- Effective date: 2026-03-01
- Owner: Someone

### POL-XYZ-1 Scope

This policy applies to everyone.

### POL-XYZ-2.1 Laptops

Laptops must be encrypted and patched within seven days.

### POL-XYZ-2.2 Phones

Phones need a passcode.
"""


def test_parse_policy_reads_metadata_and_section_text() -> None:
    sections = parse_policy(DOC, "POL-XYZ")
    assert [s.section_id for s in sections] == ["POL-XYZ-1", "POL-XYZ-2.1", "POL-XYZ-2.2"]
    laptops = sections[1]
    assert laptops.title == "Laptops"
    assert laptops.version == "2.0"
    assert laptops.effective_date == "2026-03-01"
    assert laptops.document_title == "POL-XYZ: Example Policy"
    assert laptops.text.startswith("Laptops must")
    assert "Phones" not in laptops.text


def test_duplicate_section_ids_are_rejected() -> None:
    sections = parse_policy(DOC, "POL-XYZ")
    with pytest.raises(ValueError, match="duplicate policy section"):
        PolicyIndex([*sections, sections[0]])


def test_search_ranks_the_matching_section_first_and_stems_words() -> None:
    index = PolicyIndex(parse_policy(DOC, "POL-XYZ"))
    hits = index.search("laptop encryption")
    assert hits[0].section_id == "POL-XYZ-2.1"
    assert len(index.search("laptops phones applies", top_k=2)) == 2


def test_stopword_only_and_hostile_queries_do_not_fail() -> None:
    index = PolicyIndex(parse_policy(DOC, "POL-XYZ"))
    assert index.search("the of and") == []
    assert index.search("") == []
    assert isinstance(index.search('\'; DROP TABLE docs; -- "quoted" ) ( * :'), list)
    assert index.search("laptops", top_k=0) == []


@pytest.mark.skipif(not POLICIES.exists(), reason="policies directory not present")
def test_real_corpus_loads_and_finds_the_restricted_group_rule() -> None:
    sections = load_policies(POLICIES)
    assert len(sections) == 126
    assert len({s.document_id for s in sections}) == 13
    index = PolicyIndex(sections)
    hits = index.search("Restricted group three approvals IT Security approver", top_k=5)
    assert "POL-ACC-4.3" in [s.section_id for s in hits]
