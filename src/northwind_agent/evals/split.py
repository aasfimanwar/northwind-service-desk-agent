"""Stratified dev/test split with a lock file (ADR-0005, ADR-0013, ADR-0020).

Preview (counts only, nothing written):
    PYTHONPATH=src uv run python -m northwind_agent.evals.split preview
"""

import argparse
import hashlib
import json
import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from northwind_agent.evals.dataset import Case, Json, parse_cases

DEFAULT_SEED = "northwind-eval-v1"
DEFAULT_RATIO = 0.30
LOCK_VERSION = 1


@dataclass(frozen=True)
class SplitResult:
    dev: tuple[str, ...]
    test: tuple[str, ...]


def _rank(seed: str, case_id: str) -> str:
    return hashlib.sha256(f"{seed}:{case_id}".encode()).hexdigest()


def stratum_key(case: Case) -> str:
    return f"{case.category}|{case.primary_scenario}"


def _apportion(ideal: dict[str, float], capacity: dict[str, int], total: int) -> dict[str, int]:
    """Floor plus largest remainder, capped by capacity; ties are broken by key."""
    quota = {key: min(math.floor(ideal[key] + 1e-9), capacity[key]) for key in ideal}
    remaining = total - sum(quota.values())
    while remaining > 0:
        candidates = [key for key in ideal if quota[key] < capacity[key]]
        if not candidates:
            break
        best = max(candidates, key=lambda key: (ideal[key] - quota[key], key))
        quota[best] += 1
        remaining -= 1
    return quota


def make_split(
    cases: Sequence[Case], *, seed: str, test_ratio: float = DEFAULT_RATIO
) -> SplitResult:
    """Two-level stratified split; calibration cases are forced into dev.

    Test quotas are apportioned per category first (so each category gets about its share of
    the test set), then per first-scenario tag inside the category. Both levels use floor plus
    largest remainder, capped by the non-calibration cases available. Cases inside a stratum
    are ordered by a seeded hash, so the split is deterministic.
    """
    if not 0 < test_ratio < 1:
        raise ValueError("test_ratio must be between 0 and 1")
    by_category: dict[str, dict[str, list[Case]]] = {}
    for case in cases:
        by_category.setdefault(case.category, {}).setdefault(case.primary_scenario, []).append(case)
    sizes = {cat: sum(len(m) for m in strata.values()) for cat, strata in by_category.items()}
    capacity = {
        cat: sum(1 for members in strata.values() for c in members if not c.calibration)
        for cat, strata in by_category.items()
    }
    category_quota = _apportion(
        {cat: test_ratio * size for cat, size in sizes.items()},
        capacity,
        round(test_ratio * len(cases)),
    )
    test_ids: set[str] = set()
    for category, strata in by_category.items():
        ideal = {
            scenario: category_quota[category] * len(members) / sizes[category]
            for scenario, members in strata.items()
        }
        room = {
            scenario: sum(1 for c in members if not c.calibration)
            for scenario, members in strata.items()
        }
        quota = _apportion(ideal, room, category_quota[category])
        for scenario, members in strata.items():
            eligible = sorted(
                (c for c in members if not c.calibration), key=lambda c: _rank(seed, c.id)
            )
            test_ids.update(c.id for c in eligible[: quota[scenario]])
    dev = tuple(c.id for c in cases if c.id not in test_ids)
    test = tuple(c.id for c in cases if c.id in test_ids)
    return SplitResult(dev=dev, test=test)


def _canonical(raw: Json) -> str:
    return json.dumps(raw, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def case_hash(case: Case) -> str:
    return hashlib.sha256(_canonical(case.raw).encode("utf-8")).hexdigest()


def build_lock(cases: Sequence[Case], cases_bytes: bytes, *, seed: str, test_ratio: float) -> Json:
    split = make_split(cases, seed=seed, test_ratio=test_ratio)
    return {
        "version": LOCK_VERSION,
        "seed": seed,
        "test_ratio": test_ratio,
        "stratification": "category, then first scenario tag within it; two-level floor plus "
        "largest-remainder quotas; calibration cases forced to dev",
        "cases_sha256": hashlib.sha256(cases_bytes).hexdigest(),
        "case_hashes": {c.id: case_hash(c) for c in cases},
        "dev": list(split.dev),
        "test": list(split.test),
    }


def write_lock(path: Path, lock: Json) -> None:
    if path.exists():
        raise FileExistsError("a split lock already exists; the locked split is never rewritten")
    path.write_text(
        json.dumps(lock, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )


def verify_lock(cases: Sequence[Case], cases_bytes: bytes, lock: Json) -> list[str]:
    problems: list[str] = []
    if lock.get("version") != LOCK_VERSION:
        problems.append("lock version mismatch")
    if hashlib.sha256(cases_bytes).hexdigest() != lock.get("cases_sha256"):
        problems.append("the cases file differs from the file that was locked")
    locked: Json = lock.get("case_hashes", {})
    current = {c.id: case_hash(c) for c in cases}
    changed = sum(1 for k, v in current.items() if k in locked and locked[k] != v)
    added = len(set(current) - set(locked))
    removed = len(set(locked) - set(current))
    if changed or added or removed:
        problems.append(
            f"{changed} case(s) changed, {added} added, {removed} removed since locking"
        )
    again = make_split(
        cases, seed=str(lock.get("seed")), test_ratio=float(lock.get("test_ratio", DEFAULT_RATIO))
    )
    if list(again.dev) != lock.get("dev") or list(again.test) != lock.get("test"):
        problems.append("the recomputed split differs from the locked split")
    test_ids = set(lock.get("test", []))
    if any(c.calibration and c.id in test_ids for c in cases):
        problems.append("a calibration case is in the test split")
    return problems


def select(
    cases: Sequence[Case], lock: Json, split: str, *, final_report: bool = False
) -> list[Case]:
    """Return the cases of one split. The test split is only available for the final report."""
    if split not in ("dev", "test"):
        raise ValueError("split must be 'dev' or 'test'")
    if split == "test" and not final_report:
        raise PermissionError("the test split is locked until the final report")
    ids = set(lock[split])
    return [c for c in cases if c.id in ids]


def _report(cases: Sequence[Case], split: SplitResult) -> str:
    test_ids = set(split.test)
    table: dict[str, list[int]] = {}
    for case in cases:
        row = table.setdefault(case.category, [0, 0])
        row[1 if case.id in test_ids else 0] += 1
    calibration = sum(1 for c in cases if c.calibration)
    lines = [
        f"cases {len(cases)}: dev {len(split.dev)}, test {len(split.test)}; "
        f"calibration cases (all in dev): {calibration}"
    ]
    for category in sorted(table):
        dev_n, test_n = table[category]
        lines.append(f"  {category:<22} dev {dev_n:>3}  test {test_n:>3}")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="northwind_agent.evals.split")
    parser.add_argument("command", choices=["preview", "lock", "verify"])
    parser.add_argument("--cases", type=Path, default=Path("eval/cases/cases.jsonl"))
    parser.add_argument("--lock-file", type=Path, default=Path("eval/split.lock.json"))
    parser.add_argument("--seed", default=DEFAULT_SEED)
    parser.add_argument("--ratio", type=float, default=DEFAULT_RATIO)
    parser.add_argument("--confirm-reviewed", action="store_true")
    args = parser.parse_args(argv)

    data = args.cases.read_bytes()
    cases, errors = parse_cases(data.decode("utf-8"))
    if errors:
        print("cases failed validation:")
        for error in errors:
            print(f"  {error}")
        return 2

    if args.command == "preview":
        print(_report(cases, make_split(cases, seed=args.seed, test_ratio=args.ratio)))
        return 0

    if args.command == "lock":
        if not args.confirm_reviewed:
            print("refusing to lock: pass --confirm-reviewed once every case has been reviewed")
            return 2
        lock = build_lock(cases, data, seed=args.seed, test_ratio=args.ratio)
        try:
            write_lock(args.lock_file, lock)
        except FileExistsError as exc:
            print(str(exc))
            return 2
        print(_report(cases, SplitResult(tuple(lock["dev"]), tuple(lock["test"]))))
        print(f"wrote {args.lock_file}")
        return 0

    existing: Json = json.loads(args.lock_file.read_text(encoding="utf-8"))
    problems = verify_lock(cases, data, existing)
    if problems:
        print("lock verification FAILED:")
        for problem in problems:
            print(f"  {problem}")
        return 1
    print("lock verification OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
