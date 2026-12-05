"""Shared Streamlit helpers: settings in session state, plain-language labels, small render helpers."""
from __future__ import annotations
from urllib.parse import urlparse

import pandas as pd
import streamlit as st

from reporeach.core import db
from reporeach.core.config import Settings, get_settings
from reporeach.drafting.prompts import USE_CASE_LABELS

COMPLIANCE = ("Collects public GitHub data. Check GitHub's Acceptable Use Policies and applicable law "
              "(e.g. CAN-SPAM/GDPR) before any real outreach. This MVP is dry-run only.")

# Internal draft statuses -> words a reviewer understands.
STATUS_WORDS = {"draft": "To review", "needs_edit": "Needs a fix", "approved": "Ready to send",
                "rejected": "Skipped", "dry_run_sent": "Sent", "replied": "Replied",
                "not_interested": "Not interested"}


def settings() -> Settings:
    """Env settings plus the UI's test-mode toggle. Also makes sure the DB exists."""
    base = get_settings()
    if "demo_mode" not in st.session_state:
        st.session_state.demo_mode = base.demo_mode
    s = base.with_overrides(demo_mode=st.session_state.demo_mode)
    db.init(s.db_path)
    return s


def writer_label(s: Settings) -> str:
    p = s.effective_draft_provider
    if p == "template":
        return "Fixed templates (no AI)"
    if p == "compat":
        host = urlparse(s.compat_base_url).hostname or ""
        name = ("Groq" if "groq" in host else "OpenRouter" if "openrouter" in host
                else "Ollama (on this Mac)" if host in ("localhost", "127.0.0.1") else host)
        return f"{name} · {s.compat_model}"
    return {"gemini": f"Gemini · {s.gemini_model}", "anthropic": f"Claude · {s.anthropic_model}",
            "openrouter": f"OpenRouter · {s.openrouter_model}"}.get(p, p)


def sidebar(s: Settings) -> None:
    with st.sidebar:
        st.divider()
        drex = {"live": "connected", "replay": "recorded test data", "simulated": "not set up (fake scores)"}
        st.caption(f"**Drex:** {drex.get(s.drex_mode, s.drex_mode)}")
        st.caption(f"**Message writer:** {writer_label(s)}")
        st.caption("**Sending:** never automatic, you send each message yourself")
        with st.expander("Test mode"):
            # Widget state is dropped between pages, so mirror it into a plain session key.
            st.toggle("Use recorded test data", value=st.session_state.demo_mode, key="_demo_toggle",
                      on_change=lambda: st.session_state.update(demo_mode=st.session_state._demo_toggle),
                      help="Replays saved GitHub and Drex answers for 3 sample repos. No internet, no API keys.")


def page(title: str, icon: str = "") -> Settings:
    """Common page header. Page config and the sidebar are set once in app.py."""
    s = settings()
    st.title(title)
    if s.drex_mode == "simulated":
        st.warning("No `DREX_API_KEY` in `.env`: scores come from a rough keyword guess, **not from Drex**.",
                   icon="⚠️")
    return s


def use_case_label(uc: str | None) -> str:
    return USE_CASE_LABELS.get(uc or "none", uc or "?")


def source_badge(source: str | None) -> str:
    return {"live": "Drex (live)", "replay": "Drex (recorded)", "simulated": "SIMULATED, not Drex"}.get(
        source or "", source or "?")


def prob_table(probs: dict[str, float], legend: list[str] | None = None) -> None:
    """Probability per option as progress bars (legend maps score indices to labels)."""
    for k, v in sorted(probs.items(), key=lambda kv: -kv[1]):
        label = legend[int(k)] if legend and k.isdigit() and int(k) < len(legend) else k
        c1, c2 = st.columns([1, 3])
        c1.write(f"`{label}`")
        c2.progress(min(max(float(v), 0.0), 1.0), text=f"{v:.2f}")


def drex_answers(answers: dict) -> None:
    """Render a full Drex answer set: noul as one bar, choice/score as one bar per option."""
    for qid, a in answers.items():
        st.markdown(f"**{qid}**")
        if a["type"] == "noul":
            st.progress(min(max(a["noul"], 0.0), 1.0), text=f"yes = {a['noul']:.2f}")
        elif a["type"] == "choice":
            prob_table(a["probabilities"])
        else:
            st.caption(f"expected score {a['score']:.2f}")
            prob_table(a["probabilities"], a.get("legend"))


def runs_df() -> pd.DataFrame:
    return pd.DataFrame(db.q("SELECT id, repo, source, status, repo_fit, started_at FROM runs ORDER BY id DESC"))


def run_label(r: dict) -> str:
    when = (r.get("started_at") or "")[:16].replace("T", " ")
    return f"{r['repo']}  ·  {when}" if when else r["repo"]


def run_selector(key: str = "run", allow_all: bool = True) -> int | None:
    runs = db.q("SELECT id, repo, status, started_at FROM runs ORDER BY id DESC")
    options = ([None] if allow_all else []) + [r["id"] for r in runs]
    labels = {r["id"]: f"#{r['id']} {run_label(r)}" for r in runs}
    if not options:
        return None
    return st.selectbox("Search", options, key=key, format_func=lambda i: "All searches" if i is None else labels[i])


def link_to(page: str, label: str, icon: str | None = None) -> None:
    """st.page_link that degrades to plain text when a page runs outside app.py's navigation (tests)."""
    try:
        st.page_link(page, label=label, icon=icon)
    except Exception:  # StreamlitPageNotFoundError outside st.navigation
        st.caption(label)
