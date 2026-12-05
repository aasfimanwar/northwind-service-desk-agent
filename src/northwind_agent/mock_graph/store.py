"""Load the synthetic company data into memory and index it for the mock Graph server.

The committed fixtures in data/fixtures are always loaded. The bulk data in data/generated
(gitignored, rebuilt by tools/gen_company.py) is loaded when it is present.
"""

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

Json = dict[str, Any]

DEFAULT_CLOCK = "2026-12-01T09:00:00Z"
_RULE_PROPS = ("department", "officeLocation", "country")
_RULE = re.compile(r'^user\.(?P<prop>department|officeLocation|country) -eq "(?P<value>[^"]+)"$')


@dataclass
class Store:
    company: Json
    clock: datetime
    clock_from_company: bool
    users: list[Json]
    users_by_id: dict[str, Json]
    users_by_upn: dict[str, Json]
    groups: list[Json]
    groups_by_id: dict[str, Json]
    sites: list[Json]
    sites_by_id: dict[str, Json]
    devices: list[Json]
    signins: list[Json]
    hr: dict[str, Json]
    tickets: dict[str, Json]
    explicit_members: dict[str, set[str]]
    rule_index: dict[tuple[str, str], list[str]]
    unsupported_rules: list[str] = field(default_factory=list)
    delegations: dict[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def domain(self) -> str:
        return str(self.company.get("domain", "northwind.example"))

    def members_of(self, group: Json) -> list[str]:
        """Member UPNs: explicit rows plus, for dynamic groups, the membership rule."""
        upns = set(self.explicit_members.get(group["displayName"].casefold(), set()))
        rule = group.get("membershipRule")
        if rule is not None:
            rule_match = _RULE.match(rule)
            if rule_match is not None:
                key = (rule_match["prop"], rule_match["value"].casefold())
                upns.update(self.rule_index.get(key, []))
        return sorted(upns)

    def member_users(self, group: Json) -> list[Json]:
        return [
            self.users_by_upn[upn.casefold()]
            for upn in self.members_of(group)
            if upn.casefold() in self.users_by_upn
        ]

    def owner_users(self, group: Json) -> list[Json]:
        return [
            self.users_by_upn[upn.casefold()]
            for upn in group.get("owners", [])
            if upn.casefold() in self.users_by_upn
        ]


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_jsonl(path: Path) -> list[Json]:
    rows: list[Json] = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def _find_clock(company: Json) -> tuple[str, bool]:
    now = company.get("now")
    if isinstance(now, str):
        return now, True
    return DEFAULT_CLOCK, False


def load_store(root: Path, *, include_generated: bool = True) -> Store:
    fixtures = root / "data" / "fixtures"
    generated = root / "data" / "generated"
    use_generated = include_generated and (generated / "users.jsonl").exists()

    company: Json = _read_json(fixtures / "company.json")
    clock_text, from_company = _find_clock(company)
    clock = datetime.fromisoformat(clock_text)
    if clock.tzinfo is None:
        clock = clock.replace(tzinfo=UTC)

    users: list[Json] = list(_read_json(fixtures / "people.json"))
    groups: list[Json] = list(_read_json(fixtures / "groups.json"))
    sites: list[Json] = list(_read_json(fixtures / "sites.json"))
    devices: list[Json] = list(_read_json(fixtures / "devices.json"))
    signins: list[Json] = list(_read_json(fixtures / "signins.json"))
    hr_overrides: Json = _read_json(fixtures / "hr_overrides.json")
    ticket_rows: list[Json] = list(_read_json(fixtures / "known_tickets.json"))

    explicit: dict[str, set[str]] = {}
    for group in groups:
        explicit.setdefault(group["displayName"].casefold(), set()).update(group.get("members", []))

    hr: dict[str, Json] = {}
    if use_generated:
        users += _read_jsonl(generated / "users.jsonl")
        groups += _read_jsonl(generated / "groups.jsonl")
        sites += _read_jsonl(generated / "sites.jsonl")
        devices += _read_jsonl(generated / "devices.jsonl")
        for row in _read_jsonl(generated / "memberships.jsonl"):
            explicit.setdefault(row["group"].casefold(), set()).add(row["upn"])
        for row in _read_jsonl(generated / "hr_records.jsonl"):
            hr[row["upn"].casefold()] = row
    for upn, record in hr_overrides.items():
        hr[upn.casefold()] = {"upn": upn, **record}

    for user in users:
        user.setdefault("mail", user["upn"])

    rule_index: dict[tuple[str, str], list[str]] = {}
    for user in users:
        for prop in _RULE_PROPS:
            value = user.get(prop)
            if value is not None:
                rule_index.setdefault((prop, str(value).casefold()), []).append(user["upn"])
    for upns in rule_index.values():
        upns.sort()

    unsupported = [
        f"{group['displayName']}: {group['membershipRule']}"
        for group in groups
        if group.get("membershipRule") is not None and _RULE.match(group["membershipRule"]) is None
    ]
    signins.sort(key=lambda s: str(s["time"]), reverse=True)
    delegations = _load_delegations(fixtures)
    _apply_delegations(users, delegations)

    return Store(
        company=company,
        clock=clock,
        clock_from_company=from_company,
        users=users,
        users_by_id={u["id"]: u for u in users},
        users_by_upn={u["upn"].casefold(): u for u in users},
        groups=groups,
        groups_by_id={g["id"]: g for g in groups},
        sites=sites,
        sites_by_id={s["id"]: s for s in sites},
        devices=devices,
        signins=signins,
        hr=hr,
        tickets={t["id"]: t for t in ticket_rows},
        explicit_members=explicit,
        rule_index=rule_index,
        unsupported_rules=unsupported,
        delegations=delegations,
    )


def _load_delegations(fixtures: Path) -> dict[str, tuple[str, ...]]:
    path = fixtures / "delegations.json"
    if not path.exists():
        return {}
    raw: Json = _read_json(path)
    return {
        str(person).casefold(): tuple(str(d) for d in delegates)
        for person, delegates in raw.items()
    }


def _apply_delegations(users: list[Json], delegations: dict[str, tuple[str, ...]]) -> None:
    for user in users:
        delegates = delegations.get(str(user["upn"]).casefold())
        if delegates:
            user["delegates"] = list(delegates)
