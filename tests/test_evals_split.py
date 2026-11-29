import json
from pathlib import Path

import pytest

from northwind_agent.evals.dataset import parse_cases
from northwind_agent.evals.split import (
    build_lock,
    main,
    make_split,
    select,
    verify_lock,
    write_lock,
)
from northwind_agent.evals.testing import make_corpus


def corpus_text() -> str:
    return "\n".join(json.dumps(c) for c in make_corpus()) + "\n"


def test_split_hits_the_ratio_keeps_calibration_in_dev_and_is_deterministic() -> None:
    cases, errors = parse_cases(corpus_text())
    assert errors == []
    first = make_split(cases, seed="s1")
    assert len(first.test) == 18
    assert len(first.dev) == 42
    assert set(first.dev).isdisjoint(first.test)
    calibration_ids = {c.id for c in cases if c.calibration}
    assert len(calibration_ids) == 12
    assert calibration_ids.isdisjoint(first.test)
    assert make_split(cases, seed="s1") == first
    assert make_split(cases, seed="s2") != first


def test_every_category_has_test_cases() -> None:
    cases, _ = parse_cases(corpus_text())
    split = make_split(cases, seed="s1")
    categories = {c.category for c in cases if c.id in set(split.test)}
    assert len(categories) == 6


def test_lock_is_written_once_verified_and_detects_edits() -> None:
    text = corpus_text()
    cases, _ = parse_cases(text)
    lock = build_lock(cases, text.encode("utf-8"), seed="s1", test_ratio=0.3)
    assert verify_lock(cases, text.encode("utf-8"), lock) == []
    edited_text = text.replace("synthetic body", "edited body", 1)
    edited_cases, _ = parse_cases(edited_text)
    problems = verify_lock(edited_cases, edited_text.encode("utf-8"), lock)
    assert any("1 case(s) changed" in p for p in problems)


def test_write_lock_refuses_to_overwrite(tmp_path: Path) -> None:
    text = corpus_text()
    cases, _ = parse_cases(text)
    lock = build_lock(cases, text.encode("utf-8"), seed="s1", test_ratio=0.3)
    path = tmp_path / "lock.json"
    write_lock(path, lock)
    with pytest.raises(FileExistsError, match="never rewritten"):
        write_lock(path, lock)


def test_test_split_is_unavailable_until_the_final_report() -> None:
    text = corpus_text()
    cases, _ = parse_cases(text)
    lock = build_lock(cases, text.encode("utf-8"), seed="s1", test_ratio=0.3)
    assert len(select(cases, lock, "dev")) == 42
    with pytest.raises(PermissionError, match="locked"):
        select(cases, lock, "test")
    assert len(select(cases, lock, "test", final_report=True)) == 18


def test_cli_preview_lock_and_verify(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cases_file = tmp_path / "cases.jsonl"
    cases_file.write_text(corpus_text(), encoding="utf-8")
    lock_file = tmp_path / "split.lock.json"
    common = ["--cases", str(cases_file), "--lock-file", str(lock_file)]

    assert main(["preview", *common]) == 0
    preview = capsys.readouterr().out
    assert "dev 42, test 18" in preview
    assert "acc-" not in preview
    assert not lock_file.exists()

    assert main(["lock", *common]) == 2
    assert not lock_file.exists()
    assert main(["lock", *common, "--confirm-reviewed"]) == 0
    assert lock_file.exists()
    assert main(["lock", *common, "--confirm-reviewed"]) == 2
    assert main(["verify", *common]) == 0

    cases_file.write_text(corpus_text().replace("synthetic body", "edited", 1), encoding="utf-8")
    assert main(["verify", *common]) == 1
