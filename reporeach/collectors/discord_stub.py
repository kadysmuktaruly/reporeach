"""Discord source (design stub, not implemented).

Only for servers we joined legitimately (LiteLLM, LangChain, Ollama, Hugging Face), via a bot
the server admins approved, or a manual export of #help channels. Same Drex questions as Reddit;
the output is a reply draft a human team member posts themselves, respecting each server's
self-promotion rules.
"""
from __future__ import annotations

from reporeach.collectors.base import Source
from reporeach.core.models import Signal


class DiscordStubSource(Source):
    name = "discord"

    def collect(self, target: str = "") -> list[Signal]:
        """target: path to a manual channel export (JSON). Not implemented in the MVP."""
        raise NotImplementedError("Discord collection is designed (see README) but not built in the MVP.")
