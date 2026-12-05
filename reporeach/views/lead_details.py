import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from reporeach import ui  # noqa: E402
from reporeach.core import db  # noqa: E402

ui.page("Lead details")

rows = db.q("""SELECT l.id, l.run_id, r.repo, l.login, pe.name, pe.company, l.score, l.status, l.contact_status,
                      l.is_maintainer, l.qualifying_prs, p.number, p.title, p.url, p.use_case, p.drex_fit,
                      p.fit_strength
               FROM leads l JOIN runs r ON r.id = l.run_id LEFT JOIN prs p ON p.id = l.best_pr_id
               LEFT JOIN people pe ON pe.login = l.login ORDER BY l.score DESC""")
if not rows:
    st.caption("No leads yet. Run a repo first.")
    st.stop()
df = pd.DataFrame(rows)

c1, c2, c3 = st.columns(3)
repos = c1.multiselect("Run", sorted(df["repo"].unique()))
ucs = c2.multiselect("Use case", sorted(df["use_case"].dropna().unique()))
sts = c3.multiselect("Status", sorted(df["status"].unique()))
if repos:
    df = df[df["repo"].isin(repos)]
if ucs:
    df = df[df["use_case"].isin(ucs)]
if sts:
    df = df[df["status"].isin(sts)]

view = df.assign(best_pr=df["url"], contact=df["contact_status"] != "no_public_email",
                 maintainer=df["is_maintainer"].astype(bool))[
    ["id", "login", "name", "company", "repo", "best_pr", "title", "use_case", "drex_fit", "fit_strength", "score",
     "qualifying_prs", "maintainer", "contact", "status"]]
st.dataframe(view, hide_index=True, width="stretch",
             column_config={"best_pr": st.column_config.LinkColumn("best PR", display_text=r"pull/(\d+)"),
                            "drex_fit": st.column_config.ProgressColumn("drex_fit", min_value=0, max_value=1,
                                                                        format="%.2f"),
                            "fit_strength": st.column_config.NumberColumn("strength (0-3)", format="%.1f"),
                            "score": st.column_config.NumberColumn(format="%.2f")})

st.divider()
st.subheader("Why this lead")
lead_id = st.selectbox("Lead", df["id"].tolist(),
                       format_func=lambda i: f"{df.loc[df.id == i, 'login'].item()} ({df.loc[df.id == i, 'repo'].item()})")
lead = db.one("SELECT * FROM leads WHERE id = ?", (lead_id,))
person = db.one("SELECT * FROM people WHERE login = ?", (lead["login"],)) or {}

left, right = st.columns([1, 2])
with left:
    st.markdown(f"### {person.get('name') or lead['login']}")
    st.caption(f"@{lead['login']}")
    for k in ("company", "location", "bio", "blog", "twitter", "public_email"):
        if person.get(k):
            st.write(f"**{k}**: {person[k]}")
    st.caption("Public profile fields only. Emails are never taken from commits.")
    st.metric("Lead score", f"{lead['score']:.2f}")
    st.caption("score = max(drex_fit × strength/3) + 0.15·min(#PRs,3) + 0.10·maintainer + 0.05·public contact")
    if st.button("Do not contact", type="secondary"):
        db.add_do_not_contact(lead["login"], "login", "marked from Leads page")
        if person.get("public_email"):
            db.add_do_not_contact(person["public_email"], "email", "marked from Leads page")
        db.set_lead_status(lead_id, "do_not_contact", "manual")
        st.success("Added to do-not-contact. No drafts will be created or sent.")

with right:
    prs = db.q("""SELECT * FROM prs WHERE run_id = ? AND author_login = ?
                  ORDER BY qualified DESC, drex_fit DESC""", (lead["run_id"], lead["login"]))
    for p in prs:
        best = " · ★ best PR (used in messages)" if p["id"] == lead["best_pr_id"] else ""
        title = f"#{p['number']} {p['title']}" if p["number"] else p["title"]
        with st.expander(f"{title}  ·  {p['use_case']} · fit {p['drex_fit']:.2f}"
                         f"{' · qualified' if p['qualified'] else ''}{best}", expanded=bool(best)):
            st.write(p["url"])
            calls = db.loads(p["drex_answers_json"], {})
            if calls:
                ui.drex_answers(calls)
            files = db.loads(p["files_json"], [])
            if files:
                st.caption("Changed files: " + ", ".join(files[:20]))
            hits = db.loads(p["keyword_hits_json"], [])
            if hits:
                st.caption("Keyword pre-signal (context only, not a filter): " + ", ".join(hits))
