"""M1 CLI: collect one repo into SQLite (no Drex, no drafts).

    python -m reporeach.collect BerriAI/litellm
"""
from __future__ import annotations

import sys

from reporeach.collectors.github import collect_repo, parse_repo
from reporeach.core import db
from reporeach.core.config import get_settings
from reporeach.pipeline import store_snapshot


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    s = get_settings()
    db.init(s.db_path)
    repo = parse_repo(argv[0])
    run_id = db.insert("runs", {"repo": repo, "started_at": db.now(), "status": "collected_only",
                                "demo_mode": int(s.demo_mode), "drex_mode": "n/a"})
    snap = collect_repo(repo, s, progress=lambda m: print(f"  · {m}"))
    store_snapshot(run_id, snap)
    db.update("runs", run_id, {"finished_at": db.now(), "repo_meta_json": db.dumps(snap.meta)})
    emails = sum(1 for p in snap.people.values() if p.public_email)
    print(f"\nrun {run_id}: {snap.repo} · {len(snap.prs)} PRs · {len(snap.people)} people "
          f"({emails} with a public email) · {snap.skipped_bots} bot PRs skipped · "
          f"AI deps: {', '.join(snap.ai_deps) or 'none'} · {snap.github_requests} GitHub requests")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
