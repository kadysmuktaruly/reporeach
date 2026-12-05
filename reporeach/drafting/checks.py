"""Post-checks every draft must pass (plan §7.5). Failing twice -> status needs_edit."""
from __future__ import annotations

import re

EMAIL_MAX_WORDS = 120
COMMENT_MAX_WORDS = 70
OPT_OUT = "If this isn't useful, tell me and I won't follow up."

BANNED = ["i hope this finds you well", "hope this email finds you", "revolutionary", "game-changing",
          "game changing", "leverage", "synergy", "synergies", "cutting-edge", "best-in-class",
          "circle back", "touch base", "quick call", "hop on a call", "book a call", "schedule a call"]

EMOJI = re.compile("[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F000-\U0001F2FF\U0001F900-\U0001F9FF]")


def word_count(text: str) -> int:
    return len(re.findall(r"\S+", text or ""))


def check_draft(channel: str, body: str, pr_number: int | None, subject: str = "") -> dict:
    """Return {"ok": bool, "issues": [...], "words": n}. Channel: email | comment | reddit_reply."""
    issues = []
    text = f"{subject}\n{body}"
    low = text.lower()
    words = word_count(body)
    limit = EMAIL_MAX_WORDS if channel == "email" else COMMENT_MAX_WORDS
    if channel == "reddit_reply":
        limit = 150
    if words > limit:
        issues.append(f"too long: {words} words (max {limit})")
    for b in BANNED:
        if b in low:
            issues.append(f"banned phrase: '{b}'")
    if EMOJI.search(text):
        issues.append("contains emoji")
    if pr_number is not None and not re.search(rf"(#|PR\s*#?|pull/){pr_number}\b", text, re.IGNORECASE):
        issues.append(f"does not reference PR #{pr_number}")
    if channel == "email":
        if OPT_OUT.lower() not in low:
            issues.append("missing opt-out line")
        if not subject.strip():
            issues.append("missing subject")
    if channel == "reddit_reply" and "nace" in low and "i work at nace" not in low:
        issues.append("mentions Nace without disclosure ('I work at Nace')")
    if re.search(r"\{[a-z_]+\}", text):
        issues.append("unfilled template variable")
    return {"ok": not issues, "issues": issues, "words": words}
