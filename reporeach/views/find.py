"""Step 1: paste a repo, get a plain-language answer and a short list of people."""
import streamlit as st

from reporeach import ui
from reporeach.core import db
from reporeach.pipeline import DEMO_REPOS, run_reddit_demo, run_repo

s = ui.page("Find people")
st.markdown("Paste a public GitHub repo. **Drex** reads its open pull requests and picks out the people "
            "working on code that makes a choice (which model, which tool, which document, allow or block). "
            "Those are the people Drex can help, and RepoReach drafts a short message for each one.")

# ---- input ---------------------------------------------------------------------------------
with st.form("run"):
    if s.demo_mode:
        repo = st.selectbox("Repo (test data)", DEMO_REPOS)
    else:
        repo = st.text_input("GitHub repo", placeholder="owner/repo  or  https://github.com/owner/repo")
    with st.expander("Options"):
        c1, c2 = st.columns(2)
        max_prs = c1.number_input("Pull requests to check", 1, 100, s.max_prs)
        max_leads = c2.number_input("Most people to keep", 1, 50, s.max_leads)
    go = st.form_submit_button("Find people", type="primary")

if go and not repo:
    st.warning("Paste a repo first, for example `BerriAI/litellm`.")
if go and repo:
    bar = st.progress(0.0, text="Starting")
    st.session_state.current_run = run_repo(
        repo, s.with_overrides(max_prs=int(max_prs), max_leads=int(max_leads)),
        progress=lambda m, f: bar.progress(min(f, 1.0), text=m))
    bar.empty()

# ---- results -------------------------------------------------------------------------------
runs = db.q("SELECT id, repo, status, started_at FROM runs ORDER BY id DESC")
if not runs:
    st.stop()

st.divider()
ids = [r["id"] for r in runs]
current = st.session_state.get("current_run")
if len(runs) > 1:
    run_id = st.selectbox("Showing results for", ids, index=ids.index(current) if current in ids else 0,
                          format_func=lambda i: ui.run_label(next(r for r in runs if r["id"] == i)))
else:
    run_id = ids[0]
run = db.one("SELECT * FROM runs WHERE id = ?", (run_id,))
stats = db.loads(run["stats_json"], {})
fit = db.loads(run["repo_fit_probs_json"], {})
probs = fit.get("probabilities", {})

st.subheader(run["repo"])
verdict = run["repo_fit"]
if run["status"] == "error":
    st.error(f"Something went wrong: {run['message']}")
elif verdict == "strong":
    st.success(f"**Good match.** Drex is {probs.get('strong', 0):.0%} sure this project builds AI systems "
               "where Drex is useful (routing, tools, search, guardrails).")
elif verdict == "possible":
    st.info(f"**Possible match.** Drex is {probs.get('possible', 0):.0%} sure this project has some AI "
            "features. Expect fewer people.")
else:
    st.warning(f"**Not a match.** Drex is {probs.get('none', 0):.0%} sure this project has no use for a "
               "decision model, so RepoReach stopped here and collected nothing about people.")

c = st.columns(3)
c[0].metric("Pull requests checked", stats.get("prs_analysed", 0))
c[1].metric("Relevant to Drex", stats.get("prs_qualified", 0))
c[2].metric("People to contact", stats.get("leads_kept", 0))

leads = db.q("""SELECT l.id, l.login, l.is_maintainer, l.qualifying_prs, pe.name, pe.public_email,
                       p.number, p.title, p.url, p.use_case, p.drex_fit
                FROM leads l LEFT JOIN prs p ON p.id = l.best_pr_id LEFT JOIN people pe ON pe.login = l.login
                WHERE l.run_id = ? ORDER BY l.score DESC""", (run_id,))

if leads:
    st.markdown("#### People")
    for l in leads:
        with st.container(border=True):
            who = f"**{l['name'] or l['login']}** · [@{l['login']}](https://github.com/{l['login']})"
            tags = (["maintainer"] if l["is_maintainer"] else []) + \
                   (["has public email"] if l["public_email"] else ["GitHub comment only"])
            st.markdown(f"{who}  ·  {' · '.join(tags)}")
            more = f" (and {l['qualifying_prs'] - 1} more)" if (l["qualifying_prs"] or 0) > 1 else ""
            st.markdown(f"Why: works on **{ui.use_case_label(l['use_case'])}** in "
                        f"[#{l['number']} {l['title']}]({l['url']}){more}. "
                        f"Drex is {l['drex_fit']:.0%} sure this code makes a choice Drex could handle.")
    ui.link_to("views/messages.py", label="Next: review the messages", icon=":material/arrow_forward:")
elif run["status"] == "done":
    st.markdown("#### No one to contact in this repo")
    st.write("Drex checked every pull request, and none was close enough to a choice Drex could make. "
             "Try a repo whose code is about routing models, picking tools, ranking search results, "
             "classifying text or guardrails.")
    near = db.q("""SELECT number, title, url, use_case, drex_fit FROM prs
                   WHERE run_id = ? AND number IS NOT NULL ORDER BY drex_fit DESC LIMIT 3""", (run_id,))
    if near:
        st.caption("Closest pull requests:")
        for p in near:
            st.caption(f"- [#{p['number']} {p['title']}]({p['url']}) · {ui.use_case_label(p['use_case'])} · "
                       f"Drex {p['drex_fit']:.0%}")

# ---- details, kept out of the way ----------------------------------------------------------
with st.expander("Details: Drex answers and cost"):
    if probs:
        st.caption("How well the repo fits (Drex probabilities)")
        ui.prob_table(probs)
    d = stats.get("drex", {})
    st.caption(f"{d.get('calls', 0)} Drex decisions · {d.get('tokens', 0):,} input tokens · "
               f"${d.get('cost_usd', 0):.4f} · median {d.get('median_ms', 0):.0f} ms · "
               f"source: {', '.join(ui.source_badge(x) for x in d.get('sources', [])) or '-'}")
    st.caption(f"Bot pull requests skipped: {stats.get('bots_skipped', 0)} · people skipped because they "
               f"were already found earlier: {stats.get('already_leads_skipped', 0)}")
    st.caption(ui.COMPLIANCE)
    if st.button("Delete the people data from this search"):
        n = db.purge_run_people(run_id)
        st.success(f"Deleted {n} people and their messages. Drex cost totals are kept.")

with st.expander("Try Reddit (sample posts)"):
    st.write("Runs three **made-up** Reddit posts through the same steps, to show how a public reply "
             "would look. Nothing is posted.")
    if st.button("Run Reddit sample"):
        st.session_state.current_run = run_reddit_demo(s)
        st.rerun()
