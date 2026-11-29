"""Record/replay for LLM calls, keyed by a hash of the full request (ADR-0007, ADR-0020).

REPLAY never calls the provider and raises CassetteMiss ("re-record required") on a miss.
RECORD calls the provider only on a miss. REFRESH always calls it and overwrites. Recording is
refused when the CI environment variable is set.
"""

import hashlib
import json
from collections.abc import Callable, Mapping
from enum import StrEnum
from pathlib import Path
from typing import Any

from northwind_agent.evals.dataset import Json

_FORBIDDEN_REQUEST_KEYS = frozenset(
    {"api_key", "apikey", "x-api-key", "x_api_key", "authorization"}
)


class Mode(StrEnum):
    REPLAY = "replay"
    RECORD = "record"
    REFRESH = "refresh"


class CassetteMiss(RuntimeError):
    """No recorded response for this request."""


def request_hash(request: Mapping[str, Any]) -> str:
    canonical = json.dumps(request, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _reject_credentials(value: Any, path: str = "request") -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).casefold() in _FORBIDDEN_REQUEST_KEYS:
                raise ValueError(f"request contains a credential-like field at {path}.{key}")
            _reject_credentials(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _reject_credentials(item, f"{path}[{index}]")


def mode_from_env(env: Mapping[str, str]) -> Mode:
    raw = env.get("CASSETTE_MODE", Mode.REPLAY.value)
    try:
        mode = Mode(raw)
    except ValueError:
        raise ValueError("CASSETTE_MODE must be replay, record or refresh") from None
    if env.get("CI") and mode is not Mode.REPLAY:
        raise ValueError("recording is not allowed when CI is set")
    return mode


class Cassette:
    def __init__(self, directory: Path, mode: Mode) -> None:
        self.directory = directory
        self.mode = mode
        self.hits = 0
        self.live_calls = 0

    def path_for(self, key: str) -> Path:
        return self.directory / f"{key}.json"

    def call(self, request: Json, live: Callable[[Json], Json]) -> Json:
        _reject_credentials(request)
        key = request_hash(request)
        path = self.path_for(key)
        if self.mode is not Mode.REFRESH and path.exists():
            entry: Json = json.loads(path.read_text(encoding="utf-8"))
            self.hits += 1
            response: Json = entry["response"]
            return response
        if self.mode is Mode.REPLAY:
            raise CassetteMiss(
                f"re-record required: no cassette for request {key[:12]} "
                f"(model={request.get('model')})"
            )
        response = live(request)
        self.live_calls += 1
        self.directory.mkdir(parents=True, exist_ok=True)
        entry = {"request_sha256": key, "request": request, "response": response}
        temp = path.with_suffix(".tmp")
        temp.write_text(
            json.dumps(entry, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        temp.replace(path)
        return response
