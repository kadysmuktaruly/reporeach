"""Prompt text, seed templates, and the per-use-case copy blocks used to fill them.

Templates use plain {variables} so a teammate can edit them in the UI without code:
{first_name} {repo} {pr_number} {pr_title} {pr_summary} {use_case} {drex_angle}
{proof_point} {cta} plus {key_file} {peer_tip} {sender} {opt_out}.
"""
from __future__ import annotations

from reporeach.drafting.checks import BANNED, COMMENT_MAX_WORDS, EMAIL_MAX_WORDS, OPT_OUT

USE_CASE_LABELS = {
    "llm_routing": "model routing",
    "tool_selection": "tool selection",
    "reranking": "reranking",
    "classification_triage": "classification",
    "guardrails_policy": "guardrails",
    "agent_next_action": "agent next-step choice",
    "none": "decision logic",
}

# One concrete, technical sentence pair on where Drex fits. Facts only, no benchmarks.
DREX_ANGLES = {
    "llm_routing": "The routing choice in `{key_file}` picks one model from a fixed set. Drex fits that shape: "
                   "send the request, list the candidates, get a probability per candidate in one call.",
    "tool_selection": "Picking a tool in `{key_file}` is a choice from a known list. Drex scores every tool for "
                      "a request in one call, so you can set a threshold instead of trusting one generated answer.",
    "reranking": "The ranking step in `{key_file}` judges relevance per candidate. Drex can answer that question "
                 "for many candidates in one call and return probabilities you can sort on.",
    "classification_triage": "The labelling in `{key_file}` maps input to a fixed set of categories. Drex returns a "
                             "probability per category instead of text, which makes thresholds easy.",
    "guardrails_policy": "The allow/deny check in `{key_file}` is a yes/no call against a policy. Drex returns a "
                         "probability per rule in one call, so each rule gets its own threshold.",
    "agent_next_action": "The next-step choice in `{key_file}` picks from a fixed set of actions. Drex scores each "
                         "action for the current state and returns probabilities, useful for loops and stopping.",
    "none": "The decision logic in `{key_file}` picks from a known set of options, which is the shape Drex handles.",
}

# Useful-first advice for GitHub comments: worth reading even if the reader ignores Drex.
PEER_TIPS = {
    "llm_routing": "logging which candidate was picked (and why) per request would let you tune the fallback order "
                   "from real traffic later.",
    "tool_selection": "a small eval set of (request, expected tool) pairs would catch regressions when tool "
                      "descriptions change.",
    "reranking": "keeping pre- and post-rerank scores in debug output would make relevance regressions much easier "
                 "to spot.",
    "classification_triage": "an explicit 'unsure' path when the top label has low confidence could avoid silent "
                             "misroutes.",
    "guardrails_policy": "returning which rule fired (not just allow/deny) would make false positives much easier to "
                         "debug.",
    "agent_next_action": "a max-steps guard plus logging the chosen action at each step would make loops easier to "
                         "diagnose.",
    "none": "a couple of tests that pin the expected choice for known inputs would make this safer to change.",
}

# Reddit: answer the question first; mention Drex only with disclosure. Public replies only, no DMs.
REDDIT_ANSWERS = {
    "tool_selection": "Two things helped me most with wrong-tool calls: shorter, contrastive tool descriptions "
                      "(say when NOT to use each tool), and a small eval set of 50-100 real requests with the "
                      "expected tool, so every prompt change is measured instead of guessed.",
    "classification_triage": "For a fixed set of intents you usually don't need a generative call. Embeddings + "
                             "kNN is a decent baseline if you have a few hundred labelled examples; add an "
                             "'unsure' bucket for low-similarity cases and send only those to the big model.",
    "llm_routing": "Log the request features and which model you picked, then route the easy majority to the "
                   "cheap model and keep the big one as fallback. Measure on real traffic before trusting it.",
    "reranking": "Score relevance per candidate and keep the scores around; most ranking bugs are obvious once "
                 "you can see the per-document numbers.",
    "guardrails_policy": "Split the policy into separate yes/no rules and check each one, so you can tune a "
                         "threshold per rule and see which one fired.",
    "agent_next_action": "Give the agent an explicit, small action set and log the chosen action per step; a "
                         "max-steps guard catches most loops.",
    "none": "Hard to say without more detail, but measuring on a small labelled set usually beats prompt tweaks.",
}

SEED_TEMPLATES = [
    # (name, channel, subject, body)
    ("Benchmark offer", "email", "Idea for {repo} #{pr_number} ({use_case})",
     "Hi {first_name},\n\nI read #{pr_number} in {repo} ({pr_title}). {pr_summary}\n\n{drex_angle}\n\n"
     "{proof_point} {cta}\n\n{opt_out}\n\n{sender}"),
    ("Short technical note", "email", "{repo} #{pr_number}: a note on {use_case}",
     "Hi {first_name},\n\nShort note on #{pr_number} ({pr_title}). {pr_summary}\n\n{drex_angle} {proof_point}\n\n"
     "{cta}\n\n{opt_out}\n\n{sender}"),
    ("Maintainer integration idea", "email", "Optional {use_case} backend for {repo}?",
     "Hi {first_name},\n\nI saw #{pr_number} in {repo} ({pr_title}). {pr_summary}\n\n{drex_angle}\n\n"
     "{proof_point} {cta}\n\n{opt_out}\n\n{sender}"),
    ("Benchmark offer", "comment", "",
     "Nice work on #{pr_number}. One idea for `{key_file}`: {peer_tip}\n\n"
     "Disclosure: I work at Nace AI on Drex, a model that returns a probability per option for choices like this. "
     "Happy to benchmark it on a few of your cases if useful."),
    ("Short technical note", "comment", "",
     "Thanks for #{pr_number}. Small suggestion for `{key_file}`: {peer_tip}\n\n"
     "(Disclosure: I work at Nace AI. Our Drex model scores fixed option sets like this one; docs at "
     "console.nace.ai/docs.)"),
    ("Maintainer integration idea", "comment", "",
     "#{pr_number} looks good. One thought for `{key_file}`: {peer_tip}\n\n"
     "Disclosure: I work at Nace AI. If an optional Drex backend for this choice would be welcome, I could open a "
     "small PR for review."),
    ("Helpful reply", "reddit_reply", "",
     "{reddit_answer}\n\nDisclosure: I work at Nace. For fixed-option choices like this we built Drex, which returns "
     "a probability per option instead of text. {proof_point} Happy to share how I'd set it up here if useful."),
]

CTAS = {
    "Benchmark offer": "If you share 20-30 real examples, I'll run them through Drex and send you the results.",
    "Short technical note": "Docs are at console.nace.ai/docs if you want to try it.",
    "Maintainer integration idea": "If an optional Drex backend would be welcome, I can open a small PR for review.",
}

SYSTEM_PROMPT = f"""You write short, human outreach drafts for Nace AI about Drex, a decision model.
A teammate reviews every draft before anything is sent. Write like a thoughtful engineer, not a marketer.

Rules (all mandatory):
- Plain text. No emojis. No markdown headings or bullet lists.
- Email body at most {EMAIL_MAX_WORDS} words; GitHub comment at most {COMMENT_MAX_WORDS} words.
- The first sentence references the specific PR by number (#123) and shows you understood what it does.
- Exactly one concrete, technical suggestion of where Drex fits in that PR's code (name the file or function).
- At most one proof point, and only from the FACTS provided. Never invent numbers, benchmarks or customers.
- Soft call to action (offer a benchmark on their cases, or a docs link). Never ask for a call or meeting.
- Email: end with this exact line, then the sender name on its own line: "{OPT_OUT}"
- GitHub comment: must be useful on its own even if the reader ignores Drex, and must disclose
  "I work at Nace AI". Never a pure ad.
- Never use these words or phrases: {", ".join(BANNED)}.

Output format:
- For an email: first line "Subject: <subject>", a blank line, then the body.
- For a comment: only the comment text."""


def seed_templates() -> None:
    """Seed templates for any channel that has none yet. Never overwrites or resurrects team edits."""
    from reporeach.core import db
    channels_with_templates = {t["channel"] for t in db.q("SELECT DISTINCT channel FROM templates")}
    for name, channel, subject, body in SEED_TEMPLATES:
        if channel in channels_with_templates:
            continue
        db.insert("templates", {"name": name, "channel": channel, "subject": subject, "body": body,
                                "created_at": db.now(), "updated_at": db.now()})
