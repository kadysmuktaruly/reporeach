"""End-to-end pipeline for one repo. Used by the CLI and the Streamlit Run page.

repo -> Collect repo meta -> Repo fit (Drex) -> Collect PRs + profiles -> PR fit (Drex)
     -> Leads -> Drafts -> Review queue

Repo fit runs before PR/profile collection, so a non-fit repo costs ~6 GitHub calls,
one Drex call, and collects no personal data at all.
"""
from __future__ import annotations

import statistics
from typing import Callable

from reporeach.collectors.github import (DemoFixtureMissing, GitHubClient, RateLimited, RepoSnapshot, collect_prs,
                                         collect_repo_meta, parse_repo)
from reporeach.core import db
from reporeach.core.config import Settings
from reporeach.scoring.drex_client import DrexClient
from reporeach.scoring.leads import rank_leads
from reporeach.scoring.pr_fit import score_prs
from reporeach.scoring.repo_fit import score_repo

Progress = Callable[[str, float], None]

# Repos recorded in reporeach/fixtures for offline demo mode (strong, medium, low fit).
DEMO_REPOS = ["BerriAI/litellm", "infiniflow/ragflow", "twbs/bootstrap"]


def _noop(_msg: str, _frac: float) -> None:
    pass


def store_snapshot(run_id: int, snap: RepoSnapshot) -> dict[int, int]:
    """Persist PRs and public profiles. Returns {pr_number: prs.id}."""
    ids = {}
    for pr in snap.prs:
        ids[pr.number] = db.insert("prs", {
            "run_id": run_id, "number": pr.number, "title": pr.title, "url": pr.url,
            "author_login": pr.author_login, "author_association": pr.author_association, "body": pr.body,
            "labels_json": db.dumps(pr.labels), "files_json": db.dumps(pr.files), "patch_excerpt": pr.patch_excerpt,
            "keyword_hits_json": db.dumps(pr.keyword_hits),
        })
    for p in snap.people.values():
        db.execute("""INSERT INTO people(login, name, company, blog, twitter, public_email, location, bio, fetched_at)
                      VALUES (?,?,?,?,?,?,?,?,?)
                      ON CONFLICT(login) DO UPDATE SET name=excluded.name, company=excluded.company,
                      blog=excluded.blog, twitter=excluded.twitter, public_email=excluded.public_email,
                      location=excluded.location, bio=excluded.bio, fetched_at=excluded.fetched_at""",
                   (p.login, p.name, p.company, p.blog, p.twitter, p.public_email, p.location, p.bio, db.now()))
    return ids


def drex_stats(run_id: int) -> dict:
    rows = db.q("SELECT input_tokens, latency_ms, cost_usd, source FROM drex_calls WHERE run_id = ?", (run_id,))
    if not rows:
        return {"calls": 0, "tokens": 0, "cost_usd": 0.0, "median_ms": 0.0, "sources": []}
    return {"calls": len(rows), "tokens": sum(r["input_tokens"] for r in rows),
            "cost_usd": sum(r["cost_usd"] for r in rows),
            "median_ms": statistics.median(r["latency_ms"] for r in rows),
            "sources": sorted({r["source"] for r in rows})}


def run_repo(repo_input: str, settings: Settings, progress: Progress = _noop, draft: bool = True) -> int:
    """Run the full pipeline and return the run id. Never raises for expected stops."""
    db.init(settings.db_path)
    repo = parse_repo(repo_input)
    run_id = db.insert("runs", {"repo": repo, "source": "github", "started_at": db.now(), "status": "running",
                                "demo_mode": int(settings.demo_mode), "drex_mode": settings.drex_mode})
    stats: dict = {}

    def finish(status: str, message: str = "") -> int:
        stats["drex"] = drex_stats(run_id)
        db.update("runs", run_id, {"finished_at": db.now(), "status": status, "message": message,
                                   "stats_json": db.dumps(stats)})
        progress(message or status, 1.0)
        return run_id

    gh = GitHubClient(settings)
    drex = DrexClient(settings, run_id=run_id)

    # 1. Repo metadata (no personal data yet) ----------------------------------
    try:
        snap = collect_repo_meta(repo, gh, progress=lambda m: progress(m, 0.05))
    except RateLimited as e:
        return finish("stopped", str(e))
    except DemoFixtureMissing:
        return finish("error", f"Demo mode has no recorded data for {repo}. Demo repos: {', '.join(DEMO_REPOS)}. "
                               "Turn demo mode off to analyse any public repo.")
    except Exception as e:  # 404, network
        return finish("error", f"{type(e).__name__}: {e}")
    db.update("runs", run_id, {"repo": snap.repo, "repo_meta_json": db.dumps({**snap.meta, "ai_deps": snap.ai_deps})})
    stats.update({"contributors_seen": len(snap.contributors), "github_requests": gh.requests_made})

    # 2. Repo fit: stop before touching PRs or profiles if this is not a fit ----
    progress("Drex: repo fit", 0.15)
    fit = score_repo(snap, drex)
    db.update("runs", run_id, {"repo_fit": fit.verdict, "repo_fit_probs_json": db.dumps({
        "probabilities": fit.probabilities, "confidence": fit.confidence, "uses_llms": fit.uses_llms,
        "use_case_flags": fit.use_case_flags, "summary": fit.summary, "source": fit.result.source})})
    if fit.stop:
        stats.update({"prs_collected": 0, "prs_analysed": 0, "prs_qualified": 0, "leads_kept": 0})
        return finish("low_fit", f"Low fit ({fit.confidence:.0%} 'none'): no outreach recommended. "
                                 "No PRs or profiles were collected.")

    # 3. PRs + public profiles ---------------------------------------------------
    try:
        snap = collect_prs(snap, gh, settings, progress=lambda m: progress(m, 0.25))
    except RateLimited as e:
        return finish("stopped", str(e))
    except Exception as e:
        return finish("error", f"{type(e).__name__}: {e}")
    pr_ids = store_snapshot(run_id, snap)
    stats.update({"contributors_seen": len(set(snap.contributors) | {p.author_login for p in snap.prs}),
                  "prs_collected": len(snap.prs), "bots_skipped": snap.skipped_bots,
                  "github_requests": gh.requests_made})

    # 4. PR fit -------------------------------------------------------------
    progress(f"Drex: scoring {len(snap.prs)} PRs", 0.45)
    fits = score_prs(snap.prs, fit.summary, drex)
    for f in fits:
        db.update("prs", pr_ids[f.pr.number], {
            "drex_answers_json": db.dumps(f.result.answers), "drex_fit": f.drex_fit, "use_case": f.use_case,
            "fit_strength": f.fit_strength, "seniority": f.seniority, "qualified": int(f.qualified)})

    # 5. Leads --------------------------------------------------------------
    progress("Ranking leads", 0.7)
    existing = {r["login"] for r in db.q("SELECT login FROM leads")}
    dnc = {r["value"] for r in db.q("SELECT value FROM do_not_contact WHERE kind = 'login'")}
    leads = rank_leads(fits, snap.people, snap.contributors, settings.max_leads, excluded=existing | dnc)
    lead_ids = []
    for lead in leads:
        lead_ids.append(db.insert("leads", {
            "run_id": run_id, "login": lead.login, "score": lead.score, "best_pr_id": pr_ids[lead.best.pr.number],
            "contact_status": lead.contact_status, "status": "new", "is_maintainer": int(lead.is_maintainer),
            "qualifying_prs": len(lead.qualifying), "created_at": db.now()}))
    stats.update({"prs_analysed": len(fits), "prs_qualified": sum(f.qualified for f in fits),
                  "leads_kept": len(leads),
                  "already_leads_skipped": len({f.pr.author_login for f in fits if f.qualified} & existing)})

    # 6. Drafts -------------------------------------------------------------
    if draft and lead_ids:
        from reporeach.drafting.generate import generate_for_lead
        for i, lid in enumerate(lead_ids):
            progress(f"Drafting messages ({i + 1}/{len(lead_ids)})", 0.75 + 0.2 * i / len(lead_ids))
            generate_for_lead(lid, settings)
        stats["drafts"] = db.one("SELECT COUNT(*) AS n FROM drafts d JOIN leads l ON l.id = d.lead_id "
                                 "WHERE l.run_id = ?", (run_id,))["n"]
        stats["draft_provider"] = settings.effective_draft_provider
    return finish("done", f"{len(leads)} leads from {stats['prs_qualified']} qualifying PRs.")


def run_reddit_demo(settings: Settings, progress: Progress = _noop) -> int:
    """Reddit stub through the same Drex -> lead -> draft flow (fixture posts, no network).

    Posts are stored in the `prs` table as generic signals (number = NULL) to keep the schema tiny.
    """
    from reporeach.collectors.reddit_stub import QUESTIONS, RedditStubSource
    from reporeach.drafting.generate import generate_for_lead

    db.init(settings.db_path)
    run_id = db.insert("runs", {"repo": "reddit (sample posts)", "source": "reddit", "started_at": db.now(),
                                "status": "running", "demo_mode": 1, "drex_mode": settings.drex_mode})
    drex = DrexClient(settings, run_id=run_id)
    signals = RedditStubSource().collect()
    kept = 0
    for s in signals:
        progress(f"Drex: post by u/{s.author}", 0.3)
        res = drex.decide({"subreddit": s.context["subreddit"], "post": s.text}, QUESTIONS, purpose="reddit_fit")
        use_case, _, _ = res.choice("use_case")
        fit, helpq = res.p("is_decision_problem"), res.p("asking_for_help")
        qualified = fit >= 0.6 and helpq >= 0.5 and use_case != "none"
        pid = db.insert("prs", {"run_id": run_id, "number": None, "title": s.context["title"], "url": s.url,
                                "author_login": f"reddit:{s.author}", "author_association": "",
                                "body": s.context["body"], "labels_json": db.dumps([s.context["subreddit"]]),
                                "files_json": "[]", "patch_excerpt": "", "keyword_hits_json": "[]",
                                "drex_answers_json": db.dumps(res.answers), "drex_fit": fit, "use_case": use_case,
                                "fit_strength": 3 * fit, "seniority": 0, "qualified": int(qualified)})
        login = f"reddit:{s.author}"
        if not qualified or db.one("SELECT 1 AS x FROM leads WHERE login = ?", (login,)):
            continue
        db.execute("INSERT OR IGNORE INTO people(login, name, fetched_at) VALUES (?,?,?)",
                   (login, f"u/{s.author}", db.now()))
        lid = db.insert("leads", {"run_id": run_id, "login": login, "score": round(fit, 4), "best_pr_id": pid,
                                  "contact_status": "public_reply_only", "status": "new", "is_maintainer": 0,
                                  "qualifying_prs": 1, "created_at": db.now()})
        generate_for_lead(lid, settings)
        kept += 1
    stats = {"contributors_seen": len(signals), "prs_analysed": len(signals), "prs_qualified": kept,
             "leads_kept": kept, "drex": drex_stats(run_id)}
    db.update("runs", run_id, {"finished_at": db.now(), "status": "done", "stats_json": db.dumps(stats),
                               "message": f"{kept} of {len(signals)} sample posts got a reply draft."})
    return run_id
