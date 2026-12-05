"""Tiny on-disk JSON cache keyed by a string (a URL, or a hash of a Drex request).

Why: re-running a repo should cost zero GitHub requests and zero Drex tokens,
and demo mode replays the exact same files from fixtures/ with no network.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def key_for(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


class DiskCache:
    def __init__(self, directory: Path):
        self.dir = Path(directory)

    def _path(self, key: str) -> Path:
        return self.dir / f"{key_for(key)}.json"

    def get(self, key: str) -> Any | None:
        p = self._path(key)
        if not p.exists():
            return None
        try:
            return json.loads(p.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def set(self, key: str, value: Any) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        p = self._path(key)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(value, ensure_ascii=False), "utf-8")
        tmp.replace(p)
