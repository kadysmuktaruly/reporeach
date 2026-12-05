"""Source interface: every channel (GitHub, Reddit, Discord) turns public posts into Signals.

The rest of the pipeline (Drex fit -> lead -> draft -> review) only sees Signals,
so adding a channel means writing one collect() method.
"""
from __future__ import annotations

from abc import ABC, abstractmethod

from reporeach.core.models import Signal


class Source(ABC):
    name: str = "base"

    @abstractmethod
    def collect(self, target: str) -> list[Signal]:
        """Return public signals for a target (a repo, a subreddit, a channel export)."""
