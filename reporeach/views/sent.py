"""Step 3: what you marked as sent, and who replied."""
import pandas as pd
import streamlit as st

from reporeach import ui
from reporeach.core import db
from reporeach.core.config import OUTBOX_DIR

ui.page("Sent")
st.markdown("Messages you marked as sent. When someone answers, mark it here so you can see what works.")

out = db.q("""SELECT o.id, o.at, o.channel, o.to_addr, o.target_url, o.subject, o.body, o.draft_id, d.status,
                     r.repo FROM outbox o JOIN drafts d ON d.id = o.draft_id JOIN leads l ON l.id = d.lead_id
              JOIN runs r ON r.id = l.run_id ORDER BY o.id DESC""")

c = st.columns(3)
c[0].metric("Sent", len(out))
c[1].metric("Replied", sum(o["status"] == "replied" for o in out))
c[2].metric("Not interested", sum(o["status"] == "not_interested" for o in out))

if not out:
    st.info("Nothing sent yet. Approve a message in **2. Review messages**, post it, then click **Mark as sent**.")
for o in out:
    kind = "✉️ Email" if o["channel"] == "email" else "💬 Comment"
    when = (o["at"] or "")[:16].replace("T", " ")
    with st.expander(f"{kind} to {o['to_addr']} · {o['repo']} · {when} · {ui.STATUS_WORDS.get(o['status'], o['status'])}"):
        if o["target_url"]:
            st.caption(o["target_url"])
        if o["subject"]:
            st.markdown(f"**Subject:** {o['subject']}")
        st.code(o["body"], language=None, wrap_lines=True)
        b = st.columns([1, 1, 3])
        if o["status"] == "dry_run_sent" and b[0].button("They replied", key=f"r{o['id']}"):
            db.set_draft_status(o["draft_id"], "replied", "marked by user")
            st.rerun()
        if o["status"] in ("dry_run_sent", "replied") and b[1].button("Not interested", key=f"n{o['id']}"):
            db.set_draft_status(o["draft_id"], "not_interested", "marked by user")
            st.rerun()

st.divider()
with st.expander("Never-contact list"):
    st.caption("People on this list are skipped in every future search.")
    dnc = db.q("SELECT value, kind, reason, at FROM do_not_contact ORDER BY at DESC")
    if dnc:
        st.dataframe(pd.DataFrame(dnc), hide_index=True, width="stretch")
    else:
        st.caption("Empty.")
    with st.form("dnc"):
        v = st.text_input("Add a GitHub username or email")
        if st.form_submit_button("Add") and v.strip():
            db.add_do_not_contact(v, "email" if "@" in v else "login", "added manually")
            st.rerun()
st.caption(f"A copy of every sent message is also saved in the `{OUTBOX_DIR.name}/` folder.")
