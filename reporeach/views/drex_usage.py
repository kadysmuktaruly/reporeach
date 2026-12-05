import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from reporeach import ui  # noqa: E402
from reporeach.core import db  # noqa: E402

s = ui.page("Drex usage & cost")
st.caption("Every classification in RepoReach is a Drex decision. The generative LLM only writes drafts. "
           f"Cost = input tokens × ${s.drex_price_per_m_input}/1M (output is not billed).")

run_id = ui.run_selector("usage_run")
where, params = ("WHERE run_id = ?", (run_id,)) if run_id else ("", ())
calls = pd.DataFrame(db.q(f"SELECT * FROM drex_calls {where} ORDER BY id", params))
if calls.empty:
    st.caption("No Drex calls yet.")
    st.stop()

simulated = (calls["source"] == "simulated").any()
if simulated:
    st.warning("Some or all of these calls were answered by the **simulated** stand-in (no Drex key). Token counts "
               "are estimates (~4 chars/token) and latency is not meaningful.")

m = st.columns(5)
m[0].metric("Drex decisions", len(calls))
m[1].metric("Input tokens", f"{int(calls.input_tokens.sum()):,}")
m[2].metric("Total cost", f"${calls.cost_usd.sum():.5f}")
m[3].metric("Median latency", f"{calls.latency_ms.median():.0f} ms")
m[4].metric("p90 latency", f"{calls.latency_ms.quantile(0.9):.0f} ms")
st.markdown(f"> **{len(calls)} Drex decisions · {int(calls.input_tokens.sum()) / 1000:.0f}k tokens · "
            f"${calls.cost_usd.sum():.4f} · median {calls.latency_ms.median():.0f} ms**"
            f"{' (simulated)' if simulated else ''}")

left, right = st.columns(2)
with left:
    st.subheader("By purpose")
    by = calls.groupby("purpose").agg(calls=("id", "count"), tokens=("input_tokens", "sum"),
                                      cost_usd=("cost_usd", "sum"), median_ms=("latency_ms", "median"))
    st.dataframe(by.style.format({"cost_usd": "${:.5f}", "median_ms": "{:.0f}"}), width="stretch")
    st.subheader("By source")
    st.dataframe(calls.groupby("source").agg(calls=("id", "count"), model=("model", "first")),
                 width="stretch")
with right:
    st.subheader("Latency histogram (ms)")
    bins = pd.cut(calls.latency_ms, bins=min(20, max(2, len(calls) // 3)))
    hist = calls.groupby(bins, observed=False).size().rename("calls")
    hist.index = [f"{int(i.left)}-{int(i.right)}" for i in hist.index]
    st.bar_chart(hist)

llm = pd.DataFrame(db.q(f"SELECT * FROM llm_calls {where} ORDER BY id", params))
if not llm.empty:
    st.subheader("Generative LLM usage (drafting)")
    st.dataframe(llm.groupby(["purpose", "model"]).agg(calls=("id", "count"), in_tokens=("input_tokens", "sum"),
                                                       out_tokens=("output_tokens", "sum"),
                                                       cost_usd=("cost_usd", "sum"),
                                                       median_ms=("latency_ms", "median")),
                 width="stretch")

st.divider()
st.subheader("Drex vs LLM on the same PR-fit question")
st.caption("Runs the PR-fit question through the drafting LLM on up to 10 PRs of the selected run and compares "
           "cost, latency and agreement. Needs an LLM key and demo mode off.")
if run_id:
    saved = db.one("SELECT rows_json, at FROM compare_results WHERE run_id = ? ORDER BY id DESC", (run_id,))
    if st.button("Run comparison (10 PRs)", disabled=s.effective_draft_provider == "template"):
        from reporeach.scoring.compare import compare_run
        with st.spinner("Asking the LLM..."):
            try:
                compare_run(run_id, s)
            except Exception as e:
                st.error(str(e))
        st.rerun()
    if saved:
        rows = pd.DataFrame(db.loads(saved["rows_json"], []))
        if not rows.empty:
            c = st.columns(4)
            c[0].metric("Fit agreement", f"{rows.fit_agree.mean():.0%}")
            c[1].metric("Use-case agreement", f"{rows.use_case_agree.mean():.0%}")
            c[2].metric("Cost: Drex vs LLM", f"${rows.drex_cost.sum():.5f} vs ${rows.llm_cost.sum():.4f}")
            c[3].metric("Median ms: Drex vs LLM", f"{rows.drex_ms.median():.0f} vs {rows.llm_ms.median():.0f}")
            st.dataframe(rows, hide_index=True, width="stretch")
            st.caption(f"Last run {saved['at']}")
else:
    st.caption("Select a single run to compare.")
