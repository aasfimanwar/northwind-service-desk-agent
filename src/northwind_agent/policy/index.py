"""Parse the synthetic policy documents and search them with SQLite FTS5 (BM25).

Retrieval returns ranked sections without scores. BM25 scores can differ between SQLite
builds, and everything the model sees must be identical on every machine, otherwise recorded
cassettes would miss in CI (ADR-0022).
"""

import re
import sqlite3
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

_SECTION = re.compile(r"^### (?P<id>POL-[A-Z]+-[0-9.]+)\b[ \t]*(?P<title>.*)$", re.MULTILINE)
_DOC_TITLE = re.compile(r"^# (?P<title>.+)$", re.MULTILINE)
_META = re.compile(r"^- (?P<key>Version|Effective date): (?P<value>.+)$", re.MULTILINE)
_TOKEN = re.compile(r"[a-z0-9]+")
MAX_QUERY_TOKENS = 20
STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "does",
        "for",
        "from",
        "has",
        "have",
        "how",
        "i",
        "if",
        "in",
        "is",
        "it",
        "its",
        "me",
        "my",
        "of",
        "on",
        "or",
        "our",
        "please",
        "so",
        "than",
        "that",
        "the",
        "their",
        "then",
        "there",
        "this",
        "to",
        "was",
        "we",
        "what",
        "when",
        "where",
        "which",
        "who",
        "will",
        "with",
        "would",
        "you",
        "your",
    }
)


@dataclass(frozen=True)
class Section:
    section_id: str
    document_id: str
    document_title: str
    title: str
    text: str
    version: str | None
    effective_date: str | None

    def to_json(self) -> dict[str, str | None]:
        return {
            "section_id": self.section_id,
            "document": self.document_id,
            "title": self.title,
            "version": self.version,
            "effective_date": self.effective_date,
            "text": self.text,
        }


def parse_policy(text: str, document_id: str) -> list[Section]:
    matches = list(_SECTION.finditer(text))
    header = text[: matches[0].start()] if matches else text
    title_match = _DOC_TITLE.search(header)
    document_title = title_match["title"].strip() if title_match else document_id
    meta = {m["key"]: m["value"].strip() for m in _META.finditer(header)}
    sections: list[Section] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        sections.append(
            Section(
                section_id=match["id"],
                document_id=document_id,
                document_title=document_title,
                title=match["title"].strip(),
                text=text[match.end() : end].strip(),
                version=meta.get("Version"),
                effective_date=meta.get("Effective date"),
            )
        )
    return sections


def load_policies(directory: Path) -> list[Section]:
    sections: list[Section] = []
    for path in sorted(directory.glob("POL-*.md")):
        sections.extend(parse_policy(path.read_text(encoding="utf-8"), path.stem))
    return sections


class PolicyIndex:
    def __init__(self, sections: Iterable[Section]) -> None:
        self._sections: dict[str, Section] = {}
        for section in sections:
            if section.section_id in self._sections:
                raise ValueError(f"duplicate policy section {section.section_id}")
            self._sections[section.section_id] = section
        # Read-only after construction; the lock serialises queries because the web UI
        # searches from ticket threads while the index was built in the main thread.
        self._db = sqlite3.connect(":memory:", check_same_thread=False)
        self._lock = threading.Lock()
        self._db.execute(
            "CREATE VIRTUAL TABLE docs USING fts5("
            "section_id UNINDEXED, title, body, tokenize = 'porter unicode61')"
        )
        self._db.executemany(
            "INSERT INTO docs (section_id, title, body) VALUES (?, ?, ?)",
            [(s.section_id, s.title, s.text) for s in self._sections.values()],
        )
        self._db.commit()

    def __len__(self) -> int:
        return len(self._sections)

    @property
    def section_ids(self) -> frozenset[str]:
        return frozenset(self._sections)

    def get(self, section_id: str) -> Section | None:
        return self._sections.get(section_id)

    def search(self, query: str, top_k: int = 5) -> list[Section]:
        """Best matches first. Query words are OR-ed; ties are broken by section id."""
        words = [t for t in _TOKEN.findall(query.casefold()) if len(t) > 1 and t not in STOPWORDS]
        words = list(dict.fromkeys(words))[:MAX_QUERY_TOKENS]
        if not words or top_k < 1:
            return []
        match = " OR ".join(f'"{word}"' for word in words)
        with self._lock:
            rows = self._db.execute(
                "SELECT section_id FROM docs WHERE docs MATCH ? ORDER BY rank, section_id LIMIT ?",
                (match, top_k),
            ).fetchall()
        return [self._sections[row[0]] for row in rows]
