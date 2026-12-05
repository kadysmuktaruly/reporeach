import json

import httpx
import pytest

from reporeach.core import db
from reporeach.scoring.drex_client import DrexClient, DrexError, normalise_answers, validate_questions

QUESTIONS = {
    "is_urgent": {"type": "noul", "instructions": "Does this convey urgency?"},
    "department": {"type": "choice", "instructions": "Which team?",
                   "criteria": {"billing": "Payments", "technical": "Bugs", "sales": "Pricing"}},
    "frustration": {"type": "score", "instructions": "How frustrated?", "criteria": ["Calm", "Frustrated", "Very angry"]},
}

# Response shape from the provider docs (DeepInfra example: legend as an object, noul without confidence).
RESPONSE = {
    "model": "nace-ai/drex-v1.5",
    "answers": {
        "is_urgent": {"type": "noul", "noul": 0.93},
        "department": {"type": "choice", "choice": "billing",
                       "probabilities": {"billing": 0.88, "technical": 0.10, "sales": 0.02}, "confidence": 0.88},
        "frustration": {"type": "score", "score": 1.67, "legend": {"0": "Calm", "1": "Frustrated", "2": "Very angry"},
                        "probabilities": {"0": 0.04, "1": 0.25, "2": 0.71}, "confidence": 0.45},
    },
    "usage": {"input_tokens": 96, "output_tokens": 3},
}


def test_validation_rejects_bad_questions():
    with pytest.raises(DrexError):
        validate_questions({})
    with pytest.raises(DrexError):
        validate_questions({"x": {"type": "choice", "instructions": "?", "criteria": {"only": "one"}}})
    with pytest.raises(DrexError):
        validate_questions({"x": {"type": "score", "instructions": "?", "criteria": ["a"]}})
    with pytest.raises(DrexError):
        validate_questions({f"q{i}": {"type": "noul", "instructions": "?"} for i in range(65)})
    validate_questions(QUESTIONS)


def test_normalise_handles_object_legend_and_missing_confidence():
    a = normalise_answers(RESPONSE["answers"], QUESTIONS)
    assert a["frustration"]["legend"] == ["Calm", "Frustrated", "Very angry"]
    assert a["is_urgent"]["confidence"] == pytest.approx(0.93)


def test_live_call_parses_logs_and_prices(settings):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=RESPONSE)

    s = settings.with_overrides(demo_mode=False, drex_api_key="test-key", drex_price_per_m_input=0.03)
    client = DrexClient(s, run_id=7)
    assert client.mode == "live"
    client._http = httpx.Client(base_url=s.drex_base_url, transport=httpx.MockTransport(handler),
                                headers={"Authorization": "Bearer test-key"})
    res = client.decide("Help! My payouts have been failing for 3 days.", QUESTIONS, purpose="repo_fit")

    assert seen["url"].endswith("/v1/systemone")
    assert seen["auth"] == "Bearer test-key"
    assert set(seen["body"]) == {"model", "state", "questions"}
    assert res.p("is_urgent") == pytest.approx(0.93)
    assert res.choice("department")[0] == "billing"
    assert res.score("frustration")[0] == pytest.approx(1.67)
    assert res.cost_usd == pytest.approx(96 * 0.03 / 1e6)
    row = db.one("SELECT * FROM drex_calls WHERE run_id = 7")
    assert row["source"] == "live" and row["input_tokens"] == 96 and row["purpose"] == "repo_fit"


def test_retries_on_429_then_succeeds(settings, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _s: None)
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"retry-after-ms": "10"}, json={"error": {"message": "slow down"}})
        return httpx.Response(200, json=RESPONSE)

    s = settings.with_overrides(demo_mode=False, drex_api_key="k")
    client = DrexClient(s)
    client._http = httpx.Client(base_url=s.drex_base_url, transport=httpx.MockTransport(handler))
    assert client.decide("x", QUESTIONS, "pr_fit").p("is_urgent") == pytest.approx(0.93)
    assert calls["n"] == 2


def test_no_key_means_simulated_and_is_labelled(settings):
    s = settings.with_overrides(demo_mode=False, drex_api_key="")
    res = DrexClient(s).decide("route requests to the cheapest model with fallback", QUESTIONS, "pr_fit")
    assert res.source == "simulated" and res.model == "simulated-heuristic"
    assert db.one("SELECT source FROM drex_calls")["source"] == "simulated"
