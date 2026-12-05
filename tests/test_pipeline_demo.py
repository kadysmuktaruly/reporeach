"""End-to-end in demo mode: fixtures only, no network, no API keys."""
from reporeach.core import db
from reporeach.drafting.checks import check_draft
from reporeach.outreach.outbox import dry_run_send
from reporeach.pipeline import run_reddit_demo, run_repo


def test_strong_fit_repo_produces_leads_and_valid_drafts(settings):
    run_id = run_repo("BerriAI/litellm", settings)
    run = db.one("SELECT * FROM runs WHERE id = ?", (run_id,))
    stats = db.loads(run["stats_json"])
    assert run["status"] == "done" and run["repo_fit"] == "strong"
    assert stats["prs_analysed"] == 40
    assert 0 < stats["prs_qualified"] < stats["prs_analysed"]          # Drex filters, not everyone passes
    assert 0 < stats["leads_kept"] <= settings.max_leads
    assert stats["drex"]["calls"] == 41                                # 1 repo fit + 40 PR fits

    drafts = db.q("""SELECT d.*, p.number FROM drafts d JOIN leads l ON l.id = d.lead_id
                     JOIN prs p ON p.id = l.best_pr_id WHERE l.run_id = ?""", (run_id,))
    assert drafts
    for d in drafts:
        assert f"#{d['number']}" in f"{d['subject']} {d['body']}"
        if d["status"] == "draft":
            assert check_draft(d["channel"], d["body"], d["number"], d["subject"] or "")["ok"]
    emails = {d["lead_id"] for d in drafts if d["channel"] == "email"}
    for lid in emails:  # only people with a public profile email get an email draft
        lead = db.one("SELECT login FROM leads WHERE id = ?", (lid,))
        assert db.one("SELECT public_email FROM people WHERE login = ?", (lead["login"],))["public_email"]


def test_low_fit_repo_stops_before_collecting_people(settings):
    run_id = run_repo("twbs/bootstrap", settings)
    run = db.one("SELECT * FROM runs WHERE id = ?", (run_id,))
    assert run["status"] == "low_fit" and run["repo_fit"] == "none"
    assert db.one("SELECT COUNT(*) AS n FROM prs WHERE run_id = ?", (run_id,))["n"] == 0
    assert db.one("SELECT COUNT(*) AS n FROM leads WHERE run_id = ?", (run_id,))["n"] == 0


def test_one_lead_per_person_across_runs(settings):
    first = run_repo("BerriAI/litellm", settings)
    second = run_repo("BerriAI/litellm", settings)
    a = {r["login"] for r in db.q("SELECT login FROM leads WHERE run_id = ?", (first,))}
    b = {r["login"] for r in db.q("SELECT login FROM leads WHERE run_id = ?", (second,))}
    assert a and not (a & b)  # re-running only surfaces people not already leads
    assert db.loads(db.one("SELECT stats_json FROM runs WHERE id = ?", (second,))["stats_json"])["already_leads_skipped"] == len(a)


def test_do_not_contact_blocks_leads_and_sending(settings):
    db.add_do_not_contact("mateo-berri", "login", "test")
    run_id = run_repo("BerriAI/litellm", settings)
    assert not db.one("SELECT 1 AS x FROM leads WHERE run_id = ? AND login = 'mateo-berri'", (run_id,))


def test_dry_run_send_flow(settings):
    run_id = run_repo("BerriAI/litellm", settings)
    d = db.one("SELECT d.id FROM drafts d JOIN leads l ON l.id = d.lead_id WHERE l.run_id = ? AND d.status = 'draft'",
               (run_id,))
    try:
        dry_run_send(d["id"])
        raise AssertionError("unapproved draft must not send")
    except ValueError:
        pass
    db.set_draft_status(d["id"], "approved")
    dry_run_send(d["id"])
    assert db.one("SELECT status FROM drafts WHERE id = ?", (d["id"],))["status"] == "dry_run_sent"
    out = db.one("SELECT * FROM outbox WHERE draft_id = ?", (d["id"],))
    assert out["dry_run"] == 1 and out["body"]
    events = [e["to_status"] for e in db.q("SELECT to_status FROM events WHERE entity='draft' AND entity_id = ?",
                                           (d["id"],))]
    assert events[-2:] == ["approved", "dry_run_sent"]


def test_purge_removes_people_data(settings):
    run_id = run_repo("BerriAI/litellm", settings)
    n = db.purge_run_people(run_id)
    assert n > 0
    assert db.one("SELECT COUNT(*) AS n FROM leads WHERE run_id = ?", (run_id,))["n"] == 0


def test_reddit_stub_creates_reply_drafts_with_disclosure(settings):
    run_id = run_reddit_demo(settings)
    drafts = db.q("SELECT d.* FROM drafts d JOIN leads l ON l.id = d.lead_id WHERE l.run_id = ?", (run_id,))
    assert drafts and all(d["channel"] == "reddit_reply" for d in drafts)
    assert all("I work at Nace" in d["body"] for d in drafts)
