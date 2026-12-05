"""Dry-run outbox. This is the ONLY "send" in the app, and it never leaves the machine.

It records exactly what would be sent (to, subject, body, channel, target URL) in the
`outbox` table and in outbox/YYYY-MM-DD.jsonl. There is no SMTP import and no GitHub
write call anywhere in the codebase (tests/test_no_send.py enforces this).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from reporeach.core import db
from reporeach.core.config import OUTBOX_DIR

DRY_RUN = True  # not configurable in the MVP


def dry_run_send(draft_id: int) -> int:
    d = db.one("""SELECT d.*, l.login, l.id AS lead_id, p.url AS pr_url, pe.public_email
                  FROM drafts d JOIN leads l ON l.id = d.lead_id
                  LEFT JOIN prs p ON p.id = l.best_pr_id
                  LEFT JOIN people pe ON pe.login = l.login WHERE d.id = ?""", (draft_id,))
    if d is None:
        raise ValueError(f"draft {draft_id} not found")
    if d["status"] != "approved":
        raise ValueError("Only approved drafts can be (dry-run) sent")
    if db.is_do_not_contact(d["login"], d.get("public_email") or ""):
        raise ValueError(f"{d['login']} is on the do-not-contact list")

    record = {
        "draft_id": draft_id,
        "channel": d["channel"],
        "to_addr": d["public_email"] if d["channel"] == "email" else f"@{d['login']}",
        "target_url": d["pr_url"] or "",
        "subject": d["subject"] or "",
        "body": d["body"],
        "dry_run": 1,
        "at": db.now(),
    }
    oid = db.insert("outbox", record)
    OUTBOX_DIR.mkdir(parents=True, exist_ok=True)
    path = OUTBOX_DIR / f"{datetime.now(timezone.utc):%Y-%m-%d}.jsonl"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({**record, "status": "dry_run_sent"}, ensure_ascii=False) + "\n")
    db.set_draft_status(draft_id, "dry_run_sent", "dry run: nothing left this machine")
    db.set_lead_status(d["lead_id"], "contacted_dry_run")
    return oid
