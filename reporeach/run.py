"""CLI for the whole pipeline: prints the funnel, repo fit and a ranked lead table.

    python -m reporeach.run BerriAI/litellm [--no-drafts] [--demo] [--max-prs N]
"""
from __future__ import annotations

import argparse
import sys

from reporeach.core import db
from reporeach.core.config import get_settings
from reporeach.pipeline import run_repo


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="python -m reporeach.run")
    ap.add_argument("repo")
    ap.add_argument("--no-drafts", action="store_true")
    ap.add_argument("--demo", action="store_true", help="replay fixtures, no network")
    ap.add_argument("--max-prs", type=int)
    ap.add_argument("--max-leads", type=int)
    a = ap.parse_args(argv)

    over = {}
    if a.demo:
        over["demo_mode"] = True
    if a.max_prs:
        over["max_prs"] = a.max_prs
    if a.max_leads:
        over["max_leads"] = a.max_leads
    s = get_settings(**over)
    print(f"Drex mode: {s.drex_mode} · drafts: {s.effective_draft_provider} · demo: {s.demo_mode}")
    if s.drex_mode == "simulated":
        print("  ! No DREX_API_KEY: using the local SIMULATED stand-in. Scores are NOT Drex output.")

    run_id = run_repo(a.repo, s, progress=lambda m, f: print(f"  [{f:>4.0%}] {m}"), draft=not a.no_drafts)
    run = db.one("SELECT * FROM runs WHERE id = ?", (run_id,))
    st = db.loads(run["stats_json"], {})
    fit = db.loads(run["repo_fit_probs_json"], {})
    print(f"\nRun {run_id} · {run['repo']} · status={run['status']} · {run['message']}")
    if fit:
        probs = ", ".join(f"{k}={v:.2f}" for k, v in fit["probabilities"].items())
        print(f"Repo fit: {run['repo_fit']} ({probs})")
    print(f"Funnel: contributors seen {st.get('contributors_seen', 0)} → PRs analysed {st.get('prs_analysed', 0)} "
          f"→ PRs qualified {st.get('prs_qualified', 0)} → leads kept {st.get('leads_kept', 0)}")
    d = st.get("drex", {})
    print(f"Drex: {d.get('calls', 0)} calls · {d.get('tokens', 0):,} tokens · ${d.get('cost_usd', 0):.5f} · "
          f"median {d.get('median_ms', 0):.0f} ms · source {', '.join(d.get('sources', []))}")

    leads = db.q("""SELECT l.login, l.score, l.contact_status, l.is_maintainer, p.number, p.use_case,
                           p.drex_fit, p.fit_strength, p.title
                    FROM leads l JOIN prs p ON p.id = l.best_pr_id WHERE l.run_id = ? ORDER BY l.score DESC""",
                 (run_id,))
    if leads:
        print(f"\n{'login':<22}{'score':>6}  {'use case':<22}{'fit':>5}{'str':>5}  {'PR':<8}contact")
        for l in leads:
            print(f"{l['login'][:21]:<22}{l['score']:>6.2f}  {l['use_case']:<22}{l['drex_fit']:>5.2f}"
                  f"{l['fit_strength']:>5.1f}  #{l['number']:<7}{l['contact_status']}"
                  f"{' · maintainer' if l['is_maintainer'] else ''}")
    return 0 if run["status"] in ("done", "low_fit") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
