"""SQLite access: schema, small helper functions, status changes with an audit trail.

Every function opens its own short-lived connection. That keeps it safe to call
from worker threads (Drex calls run concurrently) without a connection pool.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, repo TEXT, source TEXT DEFAULT 'github',
  started_at TEXT, finished_at TEXT, status TEXT, message TEXT,
  repo_fit TEXT, repo_fit_probs_json TEXT, repo_meta_json TEXT, stats_json TEXT,
  demo_mode INTEGER DEFAULT 0, drex_mode TEXT);
CREATE TABLE IF NOT EXISTS prs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER, number INTEGER, title TEXT, url TEXT,
  author_login TEXT, author_association TEXT, body TEXT, labels_json TEXT, files_json TEXT,
  patch_excerpt TEXT, keyword_hits_json TEXT, drex_answers_json TEXT,
  drex_fit REAL, use_case TEXT, fit_strength REAL, seniority REAL, qualified INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS people(
  login TEXT PRIMARY KEY, name TEXT, company TEXT, blog TEXT, twitter TEXT,
  public_email TEXT, location TEXT, bio TEXT, fetched_at TEXT);
CREATE TABLE IF NOT EXISTS leads(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER, login TEXT UNIQUE, score REAL,
  best_pr_id INTEGER, contact_status TEXT, status TEXT, is_maintainer INTEGER DEFAULT 0,
  qualifying_prs INTEGER DEFAULT 0, created_at TEXT);
CREATE TABLE IF NOT EXISTS drafts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id INTEGER, channel TEXT, subject TEXT, body TEXT,
  template_id INTEGER, provider TEXT, checks_json TEXT, status TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS templates(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, channel TEXT, subject TEXT, body TEXT,
  created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, entity TEXT, entity_id INTEGER,
  from_status TEXT, to_status TEXT, note TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS outbox(
  id INTEGER PRIMARY KEY AUTOINCREMENT, draft_id INTEGER, channel TEXT, to_addr TEXT,
  target_url TEXT, subject TEXT, body TEXT, dry_run INTEGER DEFAULT 1, at TEXT);
CREATE TABLE IF NOT EXISTS drex_calls(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER, purpose TEXT, model TEXT, source TEXT,
  input_tokens INTEGER, latency_ms REAL, cost_usd REAL, answers_json TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS llm_calls(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER, purpose TEXT, provider TEXT, model TEXT,
  input_tokens INTEGER, output_tokens INTEGER, latency_ms REAL, cost_usd REAL, at TEXT);
CREATE TABLE IF NOT EXISTS compare_results(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER, rows_json TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS do_not_contact(
  value TEXT PRIMARY KEY, kind TEXT, reason TEXT, at TEXT);
"""

# Allowed draft status transitions (plan §7.6). Anything else is a bug.
DRAFT_TRANSITIONS = {
    "draft": {"needs_edit", "approved", "rejected"},
    "needs_edit": {"draft", "approved", "rejected"},
    "approved": {"dry_run_sent", "rejected", "draft"},
    "rejected": {"draft"},
    "dry_run_sent": {"replied", "not_interested"},
    "replied": {"not_interested"},
    "not_interested": set(),
}

_db_path: Path | None = None


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def init(db_path: Path) -> None:
    """Create the schema and seed templates once. Safe to call on every page load."""
    global _db_path
    _db_path = Path(db_path)
    _db_path.parent.mkdir(parents=True, exist_ok=True)
    with connect() as c:
        c.executescript(SCHEMA)
    from reporeach.drafting.prompts import seed_templates  # local import: avoid a cycle
    seed_templates()


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    if _db_path is None:
        raise RuntimeError("db.init(settings.db_path) must be called first")
    conn = sqlite3.connect(_db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def q(sql: str, params: tuple | dict = ()) -> list[dict[str, Any]]:
    with connect() as c:
        return [dict(r) for r in c.execute(sql, params).fetchall()]


def one(sql: str, params: tuple | dict = ()) -> dict[str, Any] | None:
    rows = q(sql, params)
    return rows[0] if rows else None


def execute(sql: str, params: tuple | dict = ()) -> int:
    """Run a write and return lastrowid."""
    with connect() as c:
        return c.execute(sql, params).lastrowid


def insert(table: str, row: dict[str, Any]) -> int:
    cols = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    return execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", tuple(row.values()))


def update(table: str, row_id: Any, fields: dict[str, Any], key: str = "id") -> None:
    sets = ", ".join(f"{k} = ?" for k in fields)
    execute(f"UPDATE {table} SET {sets} WHERE {key} = ?", (*fields.values(), row_id))


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def loads(text: str | None, default: Any = None) -> Any:
    if not text:
        return default
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return default


# ---------- status changes (always logged) ----------

def log_event(entity: str, entity_id: int, from_status: str | None, to_status: str, note: str = "") -> None:
    insert("events", {"entity": entity, "entity_id": entity_id, "from_status": from_status,
                      "to_status": to_status, "note": note, "at": now()})


def set_draft_status(draft_id: int, to_status: str, note: str = "") -> None:
    d = one("SELECT status FROM drafts WHERE id = ?", (draft_id,))
    if d is None:
        raise ValueError(f"draft {draft_id} not found")
    frm = d["status"]
    if frm == to_status:
        return
    if to_status not in DRAFT_TRANSITIONS.get(frm, set()):
        raise ValueError(f"illegal transition {frm} -> {to_status}")
    update("drafts", draft_id, {"status": to_status, "updated_at": now()})
    log_event("draft", draft_id, frm, to_status, note)


def set_lead_status(lead_id: int, to_status: str, note: str = "") -> None:
    lead = one("SELECT status FROM leads WHERE id = ?", (lead_id,))
    if lead is None or lead["status"] == to_status:
        return
    update("leads", lead_id, {"status": to_status})
    log_event("lead", lead_id, lead["status"], to_status, note)


# ---------- do-not-contact ----------

def add_do_not_contact(value: str, kind: str, reason: str = "") -> None:
    execute("INSERT OR REPLACE INTO do_not_contact(value, kind, reason, at) VALUES (?,?,?,?)",
            (value.strip().lower(), kind, reason, now()))


def is_do_not_contact(*values: str) -> bool:
    vals = [v.strip().lower() for v in values if v]
    if not vals:
        return False
    marks = ",".join("?" for _ in vals)
    return one(f"SELECT 1 AS x FROM do_not_contact WHERE value IN ({marks})", tuple(vals)) is not None


# ---------- privacy ----------

def purge_run_people(run_id: int) -> int:
    """Delete personal data gathered by a run (profiles, leads, drafts). Keeps aggregate Drex stats."""
    leads = q("SELECT id, login FROM leads WHERE run_id = ?", (run_id,))
    logins = {l["login"] for l in leads}
    with connect() as c:
        for l in leads:
            c.execute("DELETE FROM drafts WHERE lead_id = ?", (l["id"],))
        c.execute("DELETE FROM leads WHERE run_id = ?", (run_id,))
        for login in logins:
            # Keep a profile only if another run still references it.
            still = c.execute("SELECT 1 FROM leads WHERE login = ?", (login,)).fetchone()
            if not still:
                c.execute("DELETE FROM people WHERE login = ?", (login,))
        c.execute("UPDATE prs SET author_login = '[purged]', body = '' WHERE run_id = ?", (run_id,))
    log_event("run", run_id, None, "purged", f"{len(leads)} leads removed")
    return len(leads)
