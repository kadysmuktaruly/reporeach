import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import streamlit as st  # noqa: E402

from reporeach import ui  # noqa: E402
from reporeach.core import db  # noqa: E402
from reporeach.drafting.checks import check_draft  # noqa: E402
from reporeach.drafting.generate import fill, lead_context, template_vars  # noqa: E402

s = ui.page("Message templates")
st.caption("Variables: `{first_name} {repo} {pr_number} {pr_title} {pr_summary} {use_case} {drex_angle} "
           "{proof_point} {cta} {key_file} {peer_tip} {reddit_answer} {sender} {opt_out}`. "
           "With an LLM provider the template guides structure and tone; in template mode it is filled as-is.")

templates = db.q("SELECT * FROM templates ORDER BY channel, id")
NEW = -1
ids = [NEW] + [t["id"] for t in templates]
tid = st.selectbox("Template", ids, format_func=lambda i: "+ New template" if i == NEW else
                   next(f"{t['name']} · {t['channel']}" for t in templates if t["id"] == i))
t = next((t for t in templates if t["id"] == tid), {"name": "", "channel": "email", "subject": "", "body": ""})

left, right = st.columns(2)
with left:
    with st.form(f"tpl{tid}"):
        name = st.text_input("Name", t["name"])
        channel = st.selectbox("Channel", ["email", "comment", "reddit_reply"],
                               index=["email", "comment", "reddit_reply"].index(t["channel"]))
        subject = st.text_input("Subject (email only)", t["subject"] or "")
        body = st.text_area("Body", t["body"], height=300)
        save = st.form_submit_button("Save", type="primary")
    if save:
        row = {"name": name, "channel": channel, "subject": subject, "body": body, "updated_at": db.now()}
        if tid == NEW:
            db.insert("templates", {**row, "created_at": db.now()})
        else:
            db.update("templates", tid, row)
        st.success("Saved")
        st.rerun()
    if tid != NEW and st.button("Delete template"):
        in_use = db.one("SELECT COUNT(*) AS n FROM drafts WHERE template_id = ?", (tid,))["n"]
        db.execute("DELETE FROM templates WHERE id = ?", (tid,))
        st.success(f"Deleted ({in_use} existing drafts keep their text).")
        st.rerun()

with right:
    st.subheader("Live preview")
    leads = db.q("""SELECT l.id, l.login, r.repo FROM leads l JOIN runs r ON r.id = l.run_id
                    WHERE r.source = ? ORDER BY l.score DESC LIMIT 50""",
                 ("reddit" if channel == "reddit_reply" else "github",))
    if not leads:
        st.caption("Run a repo to preview against a real lead.")
    else:
        lid = st.selectbox("Sample lead", [l["id"] for l in leads],
                           format_func=lambda i: next(f"{l['login']} ({l['repo']})" for l in leads if l["id"] == i))
        ctx = lead_context(lid)
        subj, text = fill({"subject": subject, "body": body}, template_vars(ctx, name, s.sender_name))
        if channel == "email":
            st.markdown(f"**Subject:** {subj}")
        st.code(text, language=None, wrap_lines=True)
        res = check_draft(channel, text, ctx["pr"]["number"], subj)
        (st.success if res["ok"] else st.error)(
            f"{res['words']} words · " + ("checks passed" if res["ok"] else "; ".join(res["issues"])))
