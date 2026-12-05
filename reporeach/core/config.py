"""Configuration loaded from .env.

One frozen Settings object is passed around instead of reading os.environ
everywhere, so the UI can override a value (e.g. demo mode) for a single run.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "reporeach"
DATA_DIR = ROOT / "data"
CACHE_DIR = ROOT / "cache"
OUTBOX_DIR = ROOT / "outbox"
FIXTURES_DIR = PKG / "fixtures"

load_dotenv(ROOT / ".env")


def _bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    github_token: str
    drex_api_key: str
    drex_base_url: str
    drex_endpoint_path: str
    drex_model: str
    drex_price_per_m_input: float
    draft_provider: str
    anthropic_api_key: str
    anthropic_model: str
    openrouter_api_key: str
    openrouter_model: str
    gemini_api_key: str
    gemini_model: str
    compat_base_url: str
    compat_api_key: str
    compat_model: str
    sender_name: str
    demo_mode: bool
    record_fixtures: bool
    max_prs: int
    max_leads: int
    db_path: Path

    @property
    def drex_mode(self) -> str:
        """live = real HTTP; replay = fixtures only; simulated = local stand-in (no key)."""
        if self.demo_mode:
            return "replay"
        return "live" if self.drex_api_key else "simulated"

    @property
    def effective_draft_provider(self) -> str:
        """Fall back to deterministic templates when the chosen LLM has no key or we are offline."""
        if self.demo_mode:
            return "template"
        if self.draft_provider == "anthropic" and not self.anthropic_api_key:
            return "template"
        if self.draft_provider == "openrouter" and not (self.openrouter_api_key and self.openrouter_model):
            return "template"
        if self.draft_provider == "gemini" and not self.gemini_api_key:
            return "template"
        if self.draft_provider == "compat":
            local = any(h in self.compat_base_url for h in ("localhost", "127.0.0.1"))
            if not (self.compat_base_url and self.compat_model and (self.compat_api_key or local)):
                return "template"
        return self.draft_provider

    def with_overrides(self, **kw) -> "Settings":
        return replace(self, **kw)


def get_settings(**overrides) -> Settings:
    s = Settings(
        github_token=os.getenv("GITHUB_TOKEN", ""),
        drex_api_key=os.getenv("DREX_API_KEY", ""),
        # Nace-hosted System One endpoint (verified in console.nace.ai/docs, Dec 2026).
        # DeepInfra alternative: https://api.deepinfra.com + /v1/decisions + nace-ai/drex-v1.5
        drex_base_url=os.getenv("DREX_BASE_URL", "") or "https://console.nace.ai",
        drex_endpoint_path=os.getenv("DREX_ENDPOINT_PATH", "") or "/v1/systemone",
        drex_model=os.getenv("DREX_MODEL", "") or "drex-max-v1.2",
        drex_price_per_m_input=_float("DREX_PRICE_PER_M_INPUT", 0.03),
        draft_provider=(os.getenv("DRAFT_PROVIDER", "anthropic") or "anthropic").strip().lower(),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", ""),
        anthropic_model=os.getenv("ANTHROPIC_MODEL", "") or "claude-sonnet-5-5",
        openrouter_api_key=os.getenv("OPENROUTER_API_KEY", ""),
        openrouter_model=os.getenv("OPENROUTER_MODEL", ""),
        gemini_api_key=os.getenv("GEMINI_API_KEY", "") or os.getenv("GOOGLE_API_KEY", ""),
        gemini_model=os.getenv("GEMINI_MODEL", "") or "gemini-flash-latest",
        # Any OpenAI-compatible chat API: Groq, Cerebras, OpenRouter, a local Ollama server...
        compat_base_url=(os.getenv("COMPAT_BASE_URL", "") or "").rstrip("/"),
        compat_api_key=os.getenv("COMPAT_API_KEY", ""),   # empty is fine for a local server
        compat_model=os.getenv("COMPAT_MODEL", ""),
        sender_name=os.getenv("SENDER_NAME", "") or "Alex from Nace AI",
        demo_mode=_bool("DEMO_MODE"),
        record_fixtures=_bool("RECORD_FIXTURES"),
        max_prs=_int("MAX_PRS", 40),
        max_leads=_int("MAX_LEADS", 10),
        db_path=Path(os.getenv("REPOREACH_DB", "") or DATA_DIR / "reporeach.db"),
    )
    return s.with_overrides(**overrides) if overrides else s
