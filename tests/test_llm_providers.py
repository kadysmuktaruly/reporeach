"""Gemini drafting provider: key fallback and response parsing, offline (HTTP is mocked)."""
import httpx

from reporeach.drafting import generate


def test_gemini_without_key_falls_back_to_template(settings):
    s = settings.with_overrides(demo_mode=False, draft_provider="gemini", gemini_api_key="")
    assert s.effective_draft_provider == "template"
    assert s.with_overrides(gemini_api_key="k").effective_draft_provider == "gemini"


def test_call_gemini_parses_text_and_usage(settings, monkeypatch):
    seen = {}

    def fake_post(url, **kw):
        seen["url"], seen["headers"], seen["json"] = url, kw["headers"], kw["json"]
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "candidates": [{"content": {"parts": [{"text": "thinking...", "thought": True},
                                                  {"text": "Subject: Hi\n\nBody about #12"}]}}],
            "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 20, "thoughtsTokenCount": 5}})

    monkeypatch.setattr(generate.httpx, "post", fake_post)
    s = settings.with_overrides(demo_mode=False, draft_provider="gemini", gemini_api_key="k",
                                gemini_model="models/gemini-test")
    text, tin, tout = generate._call_gemini(s, "prompt")
    assert text == "Subject: Hi\n\nBody about #12"
    assert (tin, tout) == (100, 25)
    assert seen["url"].endswith("/models/gemini-test:generateContent")
    assert seen["headers"]["x-goog-api-key"] == "k"
    assert seen["json"]["contents"][0]["parts"][0]["text"] == "prompt"


def test_compat_provider_uses_openai_format(settings, monkeypatch):
    seen = {}

    def fake_post(url, **kw):
        seen["url"], seen["headers"], seen["json"] = url, kw["headers"], kw["json"]
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "choices": [{"message": {"content": "Nice work on #7"}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 10}})

    monkeypatch.setattr(generate.httpx, "post", fake_post)
    s = settings.with_overrides(demo_mode=False, draft_provider="compat", compat_base_url="http://x/v1",
                                compat_api_key="t", compat_model="m")
    assert s.effective_draft_provider == "compat"
    assert s.with_overrides(compat_model="").effective_draft_provider == "template"
    assert s.with_overrides(compat_api_key="").effective_draft_provider == "template"  # hosted needs a key
    assert s.with_overrides(compat_api_key="", compat_base_url="http://localhost:11434/v1"
                            ).effective_draft_provider == "compat"  # local Ollama does not
    assert generate._call_compat(s, "p") == ("Nice work on #7", 50, 10)
    assert seen["url"] == "http://x/v1/chat/completions"
    assert seen["headers"]["Authorization"] == "Bearer t"
    assert seen["json"]["model"] == "m"
    # Local servers need no key: no Authorization header at all.
    generate._call_compat(s.with_overrides(compat_api_key=""), "p")
    assert seen["headers"] == {}


def test_non_json_reply_is_a_clear_error(settings, monkeypatch):
    monkeypatch.setattr(generate.httpx, "post", lambda url, **kw: httpx.Response(
        200, request=httpx.Request("POST", url), text="OK"))
    s = settings.with_overrides(compat_base_url="http://x/v1", compat_model="m")
    import pytest
    with pytest.raises(RuntimeError, match="Non-JSON"):
        generate._call_compat(s, "p")
