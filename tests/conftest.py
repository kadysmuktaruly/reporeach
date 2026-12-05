import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reporeach.core import db  # noqa: E402
from reporeach.core.config import get_settings  # noqa: E402


@pytest.fixture
def settings(tmp_path, monkeypatch):
    """Isolated DB + outbox, demo mode (no network, no keys)."""
    import reporeach.outreach.outbox as outbox
    monkeypatch.setattr(outbox, "OUTBOX_DIR", tmp_path / "outbox")
    s = get_settings(db_path=tmp_path / "test.db", demo_mode=True, drex_api_key="", anthropic_api_key="", gemini_api_key="", compat_base_url="",
                     record_fixtures=False)
    db.init(s.db_path)
    return s
