"""Append-only, hash-chained audit log (Phase 2 core; the full audit story is Phase 5).

Each entry carries the hash of the previous one, so editing or removing an entry breaks the
chain. Timestamps come from the synthetic clock passed in, never from the system clock.
"""

import hashlib
import json
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from northwind_agent.desk.redaction import redact_json

Json = dict[str, Any]
GENESIS = "0" * 64


def _digest(previous: str, body: Mapping[str, Any]) -> str:
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256((previous + canonical).encode("utf-8")).hexdigest()


class AuditLog:
    """One log per run. When a path is given the file is truncated, or with ``resume`` continued
    after its chain has been verified."""

    def __init__(
        self,
        run_id: str,
        clock: Callable[[], str],
        path: Path | None = None,
        *,
        resume: bool = False,
    ) -> None:
        self.run_id = run_id
        self._clock = clock
        self._path = path
        self._entries: list[Json] = []
        self._previous = GENESIS
        self._muted = False
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            if resume and path.exists():
                lines = path.read_text(encoding="utf-8").splitlines()
                self._entries = [json.loads(line) for line in lines]
                if not verify_chain(self._entries):
                    raise ValueError(f"the audit chain in {path.name} is broken")
                if self._entries:
                    self._previous = str(self._entries[-1]["hash"])
            else:
                path.write_text("", encoding="utf-8")

    @contextmanager
    def replaying(self) -> Iterator[None]:
        """While state is rebuilt, do not record again what is already in the log."""
        self._muted = True
        try:
            yield
        finally:
            self._muted = False

    @property
    def entries(self) -> tuple[Json, ...]:
        return tuple(self._entries)

    def append(self, event: str, data: Mapping[str, Any]) -> Json:
        if self._muted:
            return {}
        body: Json = {
            "seq": len(self._entries) + 1,
            "run_id": self.run_id,
            "time": self._clock(),
            "event": event,
            "data": redact_json(dict(data)),
        }
        entry: Json = {**body, "prev": self._previous, "hash": _digest(self._previous, body)}
        self._entries.append(entry)
        self._previous = str(entry["hash"])
        if self._path is not None:
            with self._path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(entry, sort_keys=True, ensure_ascii=False) + "\n")
        return entry


def verify_chain(entries: Sequence[Mapping[str, Any]]) -> bool:
    previous = GENESIS
    for index, entry in enumerate(entries, start=1):
        body = {k: v for k, v in entry.items() if k not in ("prev", "hash")}
        if entry.get("seq") != index or entry.get("prev") != previous:
            return False
        if entry.get("hash") != _digest(previous, body):
            return False
        previous = str(entry["hash"])
    return True
