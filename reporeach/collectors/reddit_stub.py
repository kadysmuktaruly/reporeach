"""Reddit source (stub). Returns fixture posts so the review queue can show a Reddit-style draft.

Real version (see README "Reddit & Discord"): official Reddit API, OAuth, read-only, listening on
r/LocalLLaMA, r/LangChain, r/MachineLearning, r/LLMDevs for posts like "my agent picks the wrong
tool" or "LLM classification is too slow". Output is a public, helpful reply draft with
disclosure. No DMs, ever.
"""
from __future__ import annotations

import json

from reporeach.collectors.base import Source
from reporeach.core.config import FIXTURES_DIR
from reporeach.core.models import Signal

# Drex questions for community posts (same client, same logging as GitHub).
QUESTIONS = {
    "is_decision_problem": {
        "type": "noul",
        "instructions": "Is the author struggling with a system that has to pick one option from a known set "
                        "(which model, which tool, which category, allow/deny, which document)?",
    },
    "use_case": {
        "type": "choice", "instructions": "Which decision problem is this post about?",
        "criteria": {
            "llm_routing": "Choosing which model/provider handles a request",
            "tool_selection": "Choosing which tool or function an agent calls",
            "reranking": "Ranking retrieved documents or search results",
            "classification_triage": "Classifying text into intents/labels/categories",
            "guardrails_policy": "Allow/deny or moderation decisions",
            "agent_next_action": "An agent's next step or when to stop",
            "none": "None of the above",
        },
    },
    "asking_for_help": {"type": "noul", "instructions": "Is the author asking for help or advice?"},
}


class RedditStubSource(Source):
    name = "reddit"

    def collect(self, target: str = "") -> list[Signal]:
        data = json.loads((FIXTURES_DIR / "reddit" / "posts.json").read_text("utf-8"))
        return [Signal(source="reddit", author=p["author"], text=f"{p['title']}\n\n{p['body']}", url=p["url"],
                       created_at=p["created_at"], context={"subreddit": p["subreddit"], "title": p["title"],
                                                            "body": p["body"]})
                for p in data["posts"]]
