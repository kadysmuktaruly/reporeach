"""Optional: ask the drafting LLM the same PR-fit question Drex answered, on up to 10 PRs.

Shows cost and latency side by side and the agreement rate. This is the demo moment for
"use a decision model for decisions, keep the generative model for writing".
"""
from __future__ import annotations

import json
import re

from reporeach.core import db
from reporeach.core.config import Settings
from reporeach.drafting.generate import call_llm
from reporeach.scoring.pr_fit import FIT_THRESHOLD, QUESTIONS, USE_CASE_CRITERIA

PROMPT = """You are classifying a GitHub pull request.

Question 1 (yes/no): {fit_q}
Question 2: which use case does it touch most? Options:
{options}

Pull request context (JSON):
{state}

Reply with JSON only: {{"fit": true|false, "use_case": "<option key>"}}"""


def compare_run(run_id: int, settings: Settings, n: int = 10) -> list[dict]:
    if settings.effective_draft_provider == "template":
        raise RuntimeError("Needs an LLM provider (DRAFT_PROVIDER=compat, gemini, anthropic or openrouter, with its key) and demo mode off.")
    prs = db.q("""SELECT * FROM prs WHERE run_id = ? AND drex_answers_json IS NOT NULL AND number IS NOT NULL
                  ORDER BY qualified DESC, drex_fit DESC LIMIT ?""", (run_id, n))
    run = db.one("SELECT repo_fit_probs_json FROM runs WHERE id = ?", (run_id,))
    summary = db.loads(run["repo_fit_probs_json"], {}).get("summary", "")
    options = "\n".join(f"- {k}: {v}" for k, v in USE_CASE_CRITERIA.items())
    results = []
    for p in prs:
        state = {"repo_summary": summary, "pr_title": p["title"], "pr_body": (p["body"] or "")[:1500],
                 "changed_files": db.loads(p["files_json"], [])[:40], "patch_excerpt": p["patch_excerpt"]}
        before = db.one("SELECT COALESCE(MAX(id), 0) AS m FROM llm_calls")["m"]
        text = call_llm(settings, PROMPT.format(fit_q=QUESTIONS["drex_fit"]["instructions"], options=options,
                                                state=json.dumps(state, ensure_ascii=False)),
                        run_id, purpose="compare_pr_fit")
        call = db.one("SELECT * FROM llm_calls WHERE id > ? AND purpose = 'compare_pr_fit' ORDER BY id DESC",
                      (before,))
        m = re.search(r"\{.*\}", text, re.DOTALL)
        try:
            ans = json.loads(m.group(0)) if m else {}
        except json.JSONDecodeError:
            ans = {}
        drex_call = db.one("""SELECT latency_ms, cost_usd, input_tokens FROM drex_calls
                              WHERE run_id = ? AND purpose = 'pr_fit' AND answers_json = ?""",
                           (run_id, p["drex_answers_json"])) or {}
        drex_yes = (p["drex_fit"] or 0) >= FIT_THRESHOLD
        results.append({
            "pr": p["number"], "title": p["title"][:60],
            "drex_fit": drex_yes, "llm_fit": bool(ans.get("fit")),
            "drex_use_case": p["use_case"], "llm_use_case": ans.get("use_case", "?"),
            "fit_agree": drex_yes == bool(ans.get("fit")), "use_case_agree": p["use_case"] == ans.get("use_case"),
            "drex_ms": drex_call.get("latency_ms"), "llm_ms": call["latency_ms"] if call else None,
            "drex_cost": drex_call.get("cost_usd"), "llm_cost": call["cost_usd"] if call else None,
        })
    db.execute("DELETE FROM compare_results WHERE run_id = ?", (run_id,))
    db.insert("compare_results", {"run_id": run_id, "rows_json": db.dumps(results), "at": db.now()})
    return results
