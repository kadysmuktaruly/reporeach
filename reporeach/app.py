"""RepoReach dashboard.  streamlit run reporeach/app.py

Three main steps in the sidebar (find people, review messages, sent), technical pages under Advanced.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import streamlit as st  # noqa: E402

from reporeach import ui  # noqa: E402

VIEWS = Path(__file__).with_name("views")

st.set_page_config(page_title="RepoReach", layout="wide")

nav = st.navigation({
    "Outreach": [
        st.Page(VIEWS / "find.py", title="1. Find people", icon=":material/search:", default=True),
        st.Page(VIEWS / "messages.py", title="2. Review messages", icon=":material/edit_note:"),
        st.Page(VIEWS / "sent.py", title="3. Sent", icon=":material/outbox:"),
    ],
    "Advanced": [
        st.Page(VIEWS / "lead_details.py", title="Lead details", icon=":material/person_search:"),
        st.Page(VIEWS / "templates.py", title="Message templates", icon=":material/article:"),
        st.Page(VIEWS / "drex_usage.py", title="Drex usage & cost", icon=":material/monitoring:"),
    ],
})
ui.sidebar(ui.settings())
nav.run()
