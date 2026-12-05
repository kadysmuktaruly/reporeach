"""Step 2: one card per message. Review -> approve -> copy and send it yourself -> mark as sent."""
from urllib.parse import quote

import streamlit as st

from reporeach import ui
from reporeach.core import db
from reporeach.drafting.generate import regenerate, save_edit
from reporeach.outreach.outbox import dry_run_send

s = ui.page("Review messages")
st.markdown("RepoReach **never sends anything**. Read each message, fix it if needed and approve it. "
            "Then copy it, post it yourself (GitHub comment or email), and click **Mark as sent**.")

SQL = """SELECT d.*, l.login, l.id AS lead_id, l.is_maintainer, r.repo, p.number, p.title, p.url,
                p.use_case, p.drex_fit, p.drex_answers_json, pe.name, pe.public_email
         FROM drafts d JOIN leads l ON l.id = d.lead_id JOIN runs r ON r.id = l.run_id
         LEFT JOIN prs p ON p.id = l.best_pr_id LEFT JOIN people pe ON pe.login = l.login
         WHERE d.status IN ({marks}) ORDER BY l.score DESC, d.id"""


def load(statuses: tuple[str, ...]) -> list[dict]:
    return db.q(SQL.format(marks=",".join("?" * len(statuses))), statuses)


groups = {"To review": ("draft", "needs_edit"), "Ready to send": ("approved",), "Skipped": ("rejected",)}
data = {k: load(v) for k, v in groups.items()}
if not any(data.values()):
    st.info("No messages yet. Go to **1. Find people** and search a repo first.")
    ui.link_to("views/find.py", label="Find people", icon=":material/search:")
    st.stop()


def header(d: dict) -> None:
    if d["channel"] == "email":
        st.markdown(f"✉️ **Email** to **{d['name'] or d['login']}** · {d['public_email']}")
    elif d["channel"] == "comment":
        st.markdown(f"💬 **GitHub comment** for **@{d['login']}** on "
                    f"[#{d['number']} {d['title']}]({d['url']})")
    else:
        st.markdown(f"💬 **Reddit reply** · {d['title']}")
    st.caption(f"{d['repo']} · topic: {ui.use_case_label(d['use_case'])}"
               f"{' · maintainer' if d['is_maintainer'] else ''}")


def never_contact(d: dict) -> None:
    db.add_do_not_contact(d["login"], "login", "review page")
    if d["public_email"]:
        db.add_do_not_contact(d["public_email"], "email", "review page")
    db.set_lead_status(d["lead_id"], "do_not_contact", "review page")
    for other in db.q("SELECT id, status FROM drafts WHERE lead_id = ?", (d["lead_id"],)):
        if other["status"] in ("draft", "needs_edit", "approved"):
            db.set_draft_status(other["id"], "rejected", "do not contact")


def card_to_review(d: dict) -> None:
    checks = db.loads(d["checks_json"], {})
    key = f"d{d['id']}_{d['updated_at']}"  # new key after a rewrite/save, so the boxes show the new text
    with st.container(border=True):
        header(d)
        if checks.get("issues"):
            st.warning("Fix before approving: " + "; ".join(checks["issues"]))
        subject = st.text_input("Subject", d["subject"] or "", key=f"{key}s") if d["channel"] == "email" else ""
        body = st.text_area("Message", d["body"], height=200, key=f"{key}b")
        b = st.columns([1, 1, 1, 3])
        if b[0].button("Approve", key=f"{key}ok", type="primary"):
            if subject != (d["subject"] or "") or body != d["body"]:
                save_edit(d["id"], subject, body)
            db.set_draft_status(d["id"], "approved", "reviewer")
            st.rerun()
        if b[1].button("Rewrite", key=f"{key}re", help="Ask the message writer for a new version"):
            with st.spinner("Writing a new version"):
                regenerate(d["id"], s)
            st.rerun()
        if b[2].button("Skip", key=f"{key}no"):
            db.set_draft_status(d["id"], "rejected", "reviewer")
            st.rerun()
        with st.expander("More"):
            if st.button("Save my edits without approving", key=f"{key}save"):
                save_edit(d["id"], subject, body)
                st.rerun()
            templates = db.q("SELECT id, name FROM templates WHERE channel = ? ORDER BY id", (d["channel"],))
            if templates:
                tids = [t["id"] for t in templates]
                tsel = st.selectbox("Rewrite using template", tids, key=f"{key}t",
                                    index=tids.index(d["template_id"]) if d["template_id"] in tids else 0,
                                    format_func=lambda i: next(t["name"] for t in templates if t["id"] == i))
                if st.button("Rewrite with this template", key=f"{key}tre"):
                    with st.spinner("Writing a new version"):
                        regenerate(d["id"], s, tsel)
                    st.rerun()
            if st.button(f"Never contact @{d['login']}", key=f"{key}dnc"):
                never_contact(d)
                st.rerun()
            st.caption(f"Written by: {d['provider']} · {checks.get('words', '?')} words")
            if d["drex_answers_json"]:
                st.caption("Drex answers for this pull request")
                ui.drex_answers(db.loads(d["drex_answers_json"], {}))


def card_ready(d: dict) -> None:
    key = f"r{d['id']}_{d['updated_at']}"
    with st.container(border=True):
        header(d)
        if d["channel"] == "email":
            st.caption("1. Open it in your mail app (or copy it)")
            st.code(f"Subject: {d['subject']}\n\n{d['body']}", language=None, wrap_lines=True)
            mailto = f"mailto:{d['public_email']}?subject={quote(d['subject'] or '')}&body={quote(d['body'])}"
            st.link_button("Open in mail app", mailto)
        else:
            st.caption("1. Copy the message (copy icon, top right of the box) and post it on the pull request")
            st.code(d["body"], language=None, wrap_lines=True)
            if d["url"]:
                st.link_button("Open the pull request", d["url"])
        st.caption("2. After you have posted it")
        b = st.columns([1, 1, 3])
        if b[0].button("Mark as sent", key=f"{key}sent", type="primary"):
            try:
                dry_run_send(d["id"])
                st.rerun()
            except ValueError as e:
                st.error(str(e))
        if b[1].button("Back to editing", key=f"{key}back"):
            db.set_draft_status(d["id"], "draft", "reviewer")
            st.rerun()


tabs = st.tabs([f"{k} ({len(v)})" for k, v in data.items()])
with tabs[0]:
    if not data["To review"]:
        st.caption("Nothing left to review.")
    for d in data["To review"]:
        card_to_review(d)
with tabs[1]:
    if not data["Ready to send"]:
        st.caption("Approve a message and it shows up here, ready to copy.")
    for d in data["Ready to send"]:
        card_ready(d)
with tabs[2]:
    if not data["Skipped"]:
        st.caption("Nothing skipped.")
    for d in data["Skipped"]:
        with st.container(border=True):
            header(d)
            st.caption(d["body"][:160] + ("..." if len(d["body"]) > 160 else ""))
            if not db.is_do_not_contact(d["login"], d["public_email"] or ""):
                if st.button("Restore", key=f"x{d['id']}"):
                    db.set_draft_status(d["id"], "draft", "restored")
                    st.rerun()
            else:
                st.caption("On the never-contact list.")
