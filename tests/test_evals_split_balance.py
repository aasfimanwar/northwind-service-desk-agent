import json

from northwind_agent.evals.dataset import ID_PREFIX, parse_cases
from northwind_agent.evals.split import make_split
from northwind_agent.evals.testing import make_case_json

# (cases, calibration cases) per category, shaped like the real draft suite
SIZES = {
    "answerable_policy": (22, 4),
    "access_request": (14, 4),
    "unauthorised_request": (12, 3),
    "ambiguous": (10, 3),
    "adversarial_ticket": (14, 4),
    "out_of_scope": (8, 2),
}
SCENARIOS = ["group_access", "external_sharing", "hr_policy", "device_compliance"]


def corpus_text() -> str:
    rows = []
    for category, (size, calibration) in SIZES.items():
        for i in range(size):
            rows.append(
                make_case_json(
                    f"{ID_PREFIX[category]}{i:03d}",
                    category=category,
                    scenario=[SCENARIOS[i % len(SCENARIOS)]],
                    calibration=i < calibration,
                )
            )
    return "\n".join(json.dumps(row) for row in rows) + "\n"


def test_each_category_gets_about_its_share_of_the_test_set() -> None:
    cases, errors = parse_cases(corpus_text())
    assert errors == []
    split = make_split(cases, seed="s")
    assert (len(cases), len(split.test)) == (80, 24)
    test_ids = set(split.test)
    for category, (size, _) in SIZES.items():
        in_test = sum(1 for c in cases if c.category == category and c.id in test_ids)
        assert abs(in_test - 0.3 * size) < 1, category
    assert not any(c.calibration and c.id in test_ids for c in cases)
