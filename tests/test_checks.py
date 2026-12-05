from reporeach.drafting.checks import OPT_OUT, check_draft

GOOD_EMAIL = (f"Hi Ana,\n\nI read #123 in acme/router (adds fallback routing). The routing choice in router.py picks "
              f"one model from a fixed set.\n\nHappy to run a benchmark on your cases.\n\n{OPT_OUT}\n\nAlex")


def test_good_email_passes():
    r = check_draft("email", GOOD_EMAIL, 123, subject="Idea for acme/router #123")
    assert r["ok"], r["issues"]


def test_email_needs_opt_out_subject_and_pr_number():
    r = check_draft("email", "Hi, nice repo.", 123, subject="")
    joined = " ".join(r["issues"])
    assert "opt-out" in joined and "subject" in joined and "#123" in joined


def test_banned_words_emoji_and_length():
    long_body = "word " * 80 + "#9"
    r = check_draft("comment", long_body + " this is game-changing 🚀 and we leverage synergy", 9)
    joined = " ".join(r["issues"])
    assert "too long" in joined and "game-changing" in joined and "emoji" in joined and "leverage" in joined


def test_unfilled_template_variable_flagged():
    r = check_draft("comment", "Thanks for #5, {first_name}", 5)
    assert any("template variable" in i for i in r["issues"])


def test_reddit_reply_requires_disclosure_when_mentioning_nace():
    assert not check_draft("reddit_reply", "Try Nace's model.", None)["ok"]
    assert check_draft("reddit_reply", "Try a small eval set. Disclosure: I work at Nace.", None)["ok"]
