"""Record demo fixtures (GitHub responses, and Drex answers if DREX_API_KEY is set).

    GITHUB_TOKEN=... DREX_API_KEY=... .venv/bin/python scripts/record_fixtures.py

Uses a throwaway DB, so your real leads are untouched. Re-run after getting a Drex key to
replace the simulated scores in demo mode with real recorded Drex decisions.
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reporeach.core.config import get_settings  # noqa: E402
from reporeach.pipeline import DEMO_REPOS, run_repo  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    s = get_settings(record_fixtures=True, demo_mode=False, db_path=Path(tmp) / "record.db",
                     draft_provider="template")
    print(f"Drex mode: {s.drex_mode} (only 'live' records Drex answers)")
    for repo in DEMO_REPOS:
        run_repo(repo, s, progress=lambda m, f: print(f"  {repo}: {m}"), draft=False)
print("Done. Fixtures in reporeach/fixtures/.")
