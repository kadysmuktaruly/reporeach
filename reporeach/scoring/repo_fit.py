"""Repo-level fit: one Drex call decides whether this repo is worth analysing at all.

Stopping early on a non-AI repo is a feature: it saves PR-level calls and shows
judgment (no outreach to people who have no use for a decision model).
"""
from __future__ import annotations

from dataclasses import dataclass

from reporeach.collectors.github import RepoSnapshot
from reporeach.scoring.drex_client import DrexClient, DrexResult

USE_CASES = {
    "llm_routing": "Does the project choose between LLMs/providers/deployments (routing, fallback, load balancing)?",
    "tool_selection": "Does the project make an LLM or agent pick which tool/function to call?",
    "reranking": "Does the project retrieve and rank documents/passages (RAG, search, reranking)?",
    "classification_triage": "Does the project classify text into categories (intent, labels, triage) with a model?",
    "guardrails_policy": "Does the project check content against rules (moderation, guardrails, PII, allow/deny)?",
}

QUESTIONS = {
    "repo_fit": {
        "type": "choice",
        "instructions": "How well does this software project fit a fast decision model that picks one option "
                        "from a known set (routing, tool selection, reranking, classification, guardrails)?",
        "criteria": {
            "strong": "Builds LLM, agent, RAG, routing, search or moderation systems",
            "possible": "General software with some AI/ML features, or whose users build AI apps",
            "none": "No plausible use for a decision model",
        },
    },
    "uses_llms": {"type": "noul", "instructions": "Does this project call or serve LLMs?"},
    **{k: {"type": "noul", "instructions": v} for k, v in USE_CASES.items()},
}

STOP_CONFIDENCE = 0.7


@dataclass
class RepoFit:
    verdict: str                     # strong | possible | none
    probabilities: dict[str, float]
    confidence: float
    uses_llms: float
    use_case_flags: dict[str, float]
    stop: bool
    summary: str                     # short repo summary reused as PR-level context
    result: DrexResult


def repo_state(snap: RepoSnapshot) -> dict:
    return {
        "repo": snap.repo,
        "description": snap.meta.get("description") or "",
        "topics": snap.meta.get("topics") or [],
        "language": snap.meta.get("language") or "",
        "stars": snap.meta.get("stargazers_count"),
        "ai_dependencies": snap.ai_deps,
        "readme_excerpt": snap.readme,
    }


def score_repo(snap: RepoSnapshot, drex: DrexClient) -> RepoFit:
    res = drex.decide(repo_state(snap), QUESTIONS, purpose="repo_fit")
    verdict, probs, conf = res.choice("repo_fit")
    flags = {k: res.p(k) for k in USE_CASES}
    top = [k for k, v in sorted(flags.items(), key=lambda kv: -kv[1]) if v >= 0.5]
    summary = (f"{snap.repo}: {snap.meta.get('description') or 'no description'}. "
               f"Language {snap.meta.get('language') or '?'}; AI deps: {', '.join(snap.ai_deps) or 'none'}; "
               f"likely decision use cases: {', '.join(top) or 'none detected'}.")
    return RepoFit(verdict=verdict, probabilities=probs, confidence=conf, uses_llms=res.p("uses_llms"),
                   use_case_flags=flags, stop=(verdict == "none" and conf >= STOP_CONFIDENCE),
                   summary=summary, result=res)
