"""Durable record of what the web service did, kept in SQLite (ADR-0050).

Each change of state is one row. After a restart the service replays the rows through the
same approval workflow, so the approval rules are checked again while state is rebuilt.
"""

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

Json = dict[str, Any]


class Journal:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS events "
            "(seq INTEGER PRIMARY KEY, kind TEXT NOT NULL, data TEXT NOT NULL)"
        )
        self._db.commit()

    def append(self, kind: str, data: Json) -> None:
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO events (kind, data) VALUES (?, ?)", (kind, json.dumps(data))
            )

    def events(self) -> list[tuple[str, Json]]:
        with self._lock:
            rows = self._db.execute("SELECT kind, data FROM events ORDER BY seq").fetchall()
        return [(str(kind), json.loads(data)) for kind, data in rows]

    def close(self) -> None:
        self._db.close()
