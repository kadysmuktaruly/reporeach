"""PR-level fit: one Drex call per PR (run concurrently), four questions each.

A PR qualifies when Drex leans towards a decision-shaped change (drex_fit >= 0.4)
and the expected fit strength is at least "Tangential" (score >= 1).
Lowered from 0.6 / 2.0 in Dec 2026: those were set against the simulated stand-in, and on
real Drex answers for BerriAI/litellm they qualified 0 of 40 PRs (best: 0.57 fit, 1.14 strength).
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from reporeach.core.models import PullRequest
from reporeach.scoring.drex_client import DrexClient, DrexResult

FIT_THRESHOLD = 0.4
STRENGTH_THRESHOLD = 1.0

USE_CASE_CRITERIA = {
    "llm_routing": "Chooses which model/provider/deployment handles a request, incl. fallbacks",
    "tool_selection": "Chooses which tool or function an LLM/agent should call",
    "reranking": "Orders or filters retrieved documents/results by relevance",
    "classification_triage": "Assigns a category, intent or label to an input",
    "guardrails_policy": "Decides allow/deny/flag against a content or safety policy",
    "agent_next_action": "Decides an agent's next step or when to stop",
    "none": "None of the above",
}

STRENGTH_LEVELS = ["No fit", "Tangential", "Plausible", "Direct fit"]
SENIORITY_LEVELS = ["Drive-by", "Regular contributor", "Core maintainer"]

QUESTIONS = {
    "drex_fit": {
        "type": "noul",
        "instructions": "Does this PR implement or change code that picks one option from a known set "
                        "(e.g. which model, which tool, which document, which category, allow/deny), where a "
                        "fast decision model could replace or augment an LLM call or heuristic?",
    },
    "use_case": {"type": "choice", "instructions": "Which decision use case does this PR touch most?",
                 "criteria": USE_CASE_CRITERIA},
    "fit_strength": {"type": "score",
                     "instructions": "How directly could a decision model (probabilities over a fixed option set) "
                                     "be used in the code this PR changes?",
                     "criteria": STRENGTH_LEVELS},
    "author_seniority": {"type": "score",
                         "instructions": "From the PR context and author_association, how central is the author "
                                         "to this project?",
                         "criteria": SENIORITY_LEVELS},
}


@dataclass
class PRFit:
    pr: PullRequest
    drex_fit: float
    use_case: str
    use_case_probs: dict[str, float]
    fit_strength: float
    seniority: float
    qualified: bool
    result: DrexResult


def pr_state(pr: PullRequest, repo_summary: str) -> dict:
    return {
        "repo_summary": repo_summary,
        "pr_title": pr.title,
        "pr_body": pr.body[:1500],
        "labels": pr.labels,
        "author_association": pr.author_association,
        "changed_files": pr.files[:40],
        "patch_excerpt": pr.patch_excerpt,
        "keyword_hits": pr.keyword_hits,
    }


def score_pr(pr: PullRequest, repo_summary: str, drex: DrexClient) -> PRFit:
    res = drex.decide(pr_state(pr, repo_summary), QUESTIONS, purpose="pr_fit")
    use_case, probs, _ = res.choice("use_case")
    fit = res.p("drex_fit")
    strength, _, _ = res.score("fit_strength")
    seniority, _, _ = res.score("author_seniority")
    return PRFit(pr=pr, drex_fit=fit, use_case=use_case, use_case_probs=probs, fit_strength=strength,
                 seniority=seniority,
                 qualified=fit >= FIT_THRESHOLD and strength >= STRENGTH_THRESHOLD and use_case != "none",
                 result=res)


def score_prs(prs: list[PullRequest], repo_summary: str, drex: DrexClient, workers: int = 8) -> list[PRFit]:
    with ThreadPoolExecutor(max_workers=workers) as ex:
        return list(ex.map(lambda p: score_pr(p, repo_summary, drex), prs))
