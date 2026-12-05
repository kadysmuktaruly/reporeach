"""Drex client: one class, provider chosen by config (Nace hosted, DeepInfra, OpenRouter).

Drex answers typed questions (noul = yes/no, choice, score) about a `state` with a
probability per option, in one forward pass. All scoring in RepoReach goes through
here, and every call is logged to `drex_calls` (tokens, latency, cost) so the
dashboard can show what the workload actually cost.

Modes (Settings.drex_mode):
- live       real HTTP call; with RECORD_FIXTURES=true the response is saved for demo mode
- replay     demo mode: answers come from fixtures/drex, no network
- simulated  no API key: a transparent keyword heuristic stands in. Its answers are
             flagged source="simulated" everywhere in the UI and are NOT Drex output.
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from dataclasses import dataclass
from typing import Any

import httpx

from reporeach.core import db
from reporeach.core.cache import DiskCache
from reporeach.core.config import FIXTURES_DIR, Settings

MAX_QUESTIONS = 64          # strictest provider limit (DeepInfra); Nace allows 512
CHOICE_LIMITS = (2, 52)
SCORE_LIMITS = (2, 10)


class DrexError(RuntimeError):
    pass


@dataclass
class DrexResult:
    answers: dict[str, dict[str, Any]]
    input_tokens: int
    latency_ms: float
    cost_usd: float
    source: str        # live | replay | simulated
    model: str

    # Convenience accessors with normalised shapes ------------------------
    def p(self, qid: str) -> float:
        """Probability of 'yes' for a noul question."""
        return float(self.answers[qid]["noul"])

    def choice(self, qid: str) -> tuple[str, dict[str, float], float]:
        a = self.answers[qid]
        return a["choice"], a["probabilities"], float(a.get("confidence", max(a["probabilities"].values())))

    def score(self, qid: str) -> tuple[float, dict[str, float], list[str]]:
        a = self.answers[qid]
        return float(a["score"]), a["probabilities"], a.get("legend", [])


def validate_questions(questions: dict[str, dict]) -> None:
    """Fail fast with a readable error instead of a provider 422."""
    if not 1 <= len(questions) <= MAX_QUESTIONS:
        raise DrexError(f"Drex takes 1-{MAX_QUESTIONS} questions, got {len(questions)}")
    for qid, q in questions.items():
        t = q.get("type")
        if t == "noul":
            if not (q.get("instructions") or q.get("criteria")):
                raise DrexError(f"{qid}: noul needs instructions or criteria")
        elif t == "choice":
            crit = q.get("criteria")
            if not isinstance(crit, dict) or not CHOICE_LIMITS[0] <= len(crit) <= CHOICE_LIMITS[1]:
                raise DrexError(f"{qid}: choice needs a criteria object with 2-52 entries")
        elif t == "score":
            crit = q.get("criteria")
            if not isinstance(crit, list) or not SCORE_LIMITS[0] <= len(crit) <= SCORE_LIMITS[1]:
                raise DrexError(f"{qid}: score needs a criteria list with 2-10 levels")
        else:
            raise DrexError(f"{qid}: unknown question type {t!r}")


def normalise_answers(raw: dict[str, Any], questions: dict[str, dict]) -> dict[str, dict]:
    """Providers differ slightly (score legend as list vs object, noul confidence present or not)."""
    out = {}
    for qid, a in raw.items():
        a = dict(a)
        if a.get("type") == "score":
            legend = a.get("legend")
            if isinstance(legend, dict):
                a["legend"] = [legend[k] for k in sorted(legend, key=int)]
            elif legend is None:
                a["legend"] = list(questions.get(qid, {}).get("criteria", []))
            a["probabilities"] = {str(k): float(v) for k, v in a.get("probabilities", {}).items()}
        if a.get("type") == "noul":
            a["noul"] = float(a["noul"])
            a.setdefault("confidence", max(a["noul"], 1 - a["noul"]))
        out[qid] = a
    return out


class DrexClient:
    def __init__(self, settings: Settings, run_id: int | None = None):
        self.s = settings
        self.run_id = run_id
        self.mode = settings.drex_mode
        self.fixtures = DiskCache(FIXTURES_DIR / "drex")
        self._lock = threading.Lock()
        self.calls = 0
        self._http = None
        if self.mode == "live":
            self._http = httpx.Client(
                base_url=settings.drex_base_url.rstrip("/"), timeout=60,
                headers={"Authorization": f"Bearer {settings.drex_api_key}", "Content-Type": "application/json"},
            )

    # ------------------------------------------------------------------
    def decide(self, state: Any, questions: dict[str, dict], purpose: str) -> DrexResult:
        validate_questions(questions)
        fixture_key = json.dumps({"state": state, "questions": questions}, sort_keys=True, ensure_ascii=False)

        if self.mode == "replay":
            rec = self.fixtures.get(fixture_key)
            if rec is not None:
                result = self._result_from_record(rec, source="replay", questions=questions)
            else:
                # Demo fixtures were recorded without a Drex key, or this request is new.
                result = simulate(state, questions, self.s)
        elif self.mode == "live":
            result = self._call_live(state, questions)
            if self.s.record_fixtures:
                self.fixtures.set(fixture_key, {"answers": result.answers, "usage": {"input_tokens": result.input_tokens},
                                                "latency_ms": result.latency_ms, "model": result.model})
        else:
            result = simulate(state, questions, self.s)

        self._log(purpose, result)
        return result

    # ------------------------------------------------------------------
    def _call_live(self, state: Any, questions: dict[str, dict]) -> DrexResult:
        body = {"model": self.s.drex_model, "state": state, "questions": questions}
        last_err = ""
        for attempt in range(4):
            t0 = time.perf_counter()
            try:
                r = self._http.post(self.s.drex_endpoint_path, json=body)
            except httpx.HTTPError as e:
                last_err = str(e)
                time.sleep(1.0 * (attempt + 1))
                continue
            latency = (time.perf_counter() - t0) * 1000
            if r.status_code in (429, 500, 503, 529) and attempt < 3:
                wait_ms = r.headers.get("retry-after-ms")
                wait = float(wait_ms) / 1000 if wait_ms else float(r.headers.get("retry-after", 1.5 * (attempt + 1)))
                time.sleep(min(wait, 20))
                last_err = f"HTTP {r.status_code}"
                continue
            if r.status_code >= 400:
                raise DrexError(f"Drex HTTP {r.status_code}: {r.text[:400]}")
            data = r.json()
            rec = {"answers": data["answers"], "usage": data.get("usage", {}), "latency_ms": latency,
                   "model": data.get("model", self.s.drex_model)}
            return self._result_from_record(rec, source="live", questions=questions)
        raise DrexError(f"Drex call failed after retries: {last_err}")

    def _result_from_record(self, rec: dict, source: str, questions: dict) -> DrexResult:
        tokens = int(rec.get("usage", {}).get("input_tokens", 0))
        return DrexResult(
            answers=normalise_answers(rec["answers"], questions), input_tokens=tokens,
            latency_ms=float(rec.get("latency_ms", 0.0)),
            cost_usd=tokens * self.s.drex_price_per_m_input / 1_000_000,
            source=source, model=rec.get("model", self.s.drex_model),
        )

    def _log(self, purpose: str, r: DrexResult) -> None:
        with self._lock:
            self.calls += 1
        db.insert("drex_calls", {
            "run_id": self.run_id, "purpose": purpose, "model": r.model, "source": r.source,
            "input_tokens": r.input_tokens, "latency_ms": round(r.latency_ms, 1),
            "cost_usd": r.cost_usd, "answers_json": db.dumps(r.answers), "at": db.now(),
        })


# ======================================================================
# Simulated Drex: used ONLY when there is no API key (or no fixture in demo mode).
# A deliberately simple keyword heuristic so the app is demoable offline.
# Every result it produces is labelled source="simulated" in the DB and the UI.
# ======================================================================

USE_CASE_TERMS = {
    "llm_routing": ["route", "router", "routing", "fallback", "model selection", "load balanc", "provider", "deployment"],
    "tool_selection": ["tool_choice", "tool selection", "function call", "function_call", "tools", "mcp", "tool call"],
    "reranking": ["rerank", "ranking", "retriev", "search", "embedding", "bm25", "relevance", "top_k", "hybrid"],
    "classification_triage": ["classif", "intent", "triage", "label", "categor", "sentiment", "detect"],
    "guardrails_policy": ["guardrail", "moderat", "policy", "safety", "pii", "jailbreak", "allowlist", "deny", "redact"],
    "agent_next_action": ["agent", "planner", "next action", "workflow", "step", "orchestrat", "graph"],
}
AI_TERMS = ["llm", "openai", "anthropic", "gpt", "claude", "agent", "rag", "embedding", "langchain", "prompt",
            "inference", "model", "completion", "chat", "vector", "retriev", "litellm", "transformers", "vllm"]


def _text_of(state: Any) -> str:
    return (state if isinstance(state, str) else json.dumps(state, ensure_ascii=False)).lower()


def _count(text: str, terms: list[str]) -> int:
    return sum(len(re.findall(re.escape(t), text)) for t in terms)


def _sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-x))


def _softmax(scores: dict[str, float]) -> dict[str, float]:
    m = max(scores.values())
    exp = {k: math.exp(v - m) for k, v in scores.items()}
    z = sum(exp.values())
    return {k: round(v / z, 4) for k, v in exp.items()}


def simulate(state: Any, questions: dict[str, dict], settings: Settings) -> DrexResult:
    t0 = time.perf_counter()
    assoc = ""
    is_pr = isinstance(state, dict) and "pr_title" in state
    if is_pr:
        # PR-level: judge only the PR's own evidence (the repo summary is shared by every PR).
        # Title and file paths count 3x: they say what the change is *about*.
        assoc = str(state.get("author_association", "")).upper()
        strong = f"{state.get('pr_title', '')} {' '.join(state.get('changed_files', []))}".lower()
        weak = f"{state.get('pr_body', '')} {state.get('patch_excerpt', '')}".lower()
        text = f"{strong} {weak}"
        uc_hits = {k: 3 * _count(strong, v) + _count(weak, v) for k, v in USE_CASE_TERMS.items()}
    else:
        text = _text_of(state)
        uc_hits = {k: _count(text, v) for k, v in USE_CASE_TERMS.items()}
    ai = _count(text, AI_TERMS)
    total_uc = sum(uc_hits.values())
    evidence = math.log1p(total_uc)  # diminishing returns: 40 hits is not 4x better than 10

    answers: dict[str, dict] = {}
    for qid, q in questions.items():
        t = q["type"]
        if t == "noul":
            if qid in uc_hits:
                x = -2.4 + 1.1 * math.log1p(uc_hits[qid])
            elif qid in ("uses_llms",):
                x = -2.5 + 1.2 * math.log1p(ai)
            elif qid in ("drex_fit", "is_decision_problem"):
                # Short posts carry less text than PR diffs, so each hit counts for more.
                x = -3.2 + 1.3 * evidence if is_pr else -2.8 + 1.7 * evidence
            elif qid == "asking_for_help":
                x = -0.5 + 1.2 * text.count("?") + 1.0 * ("how do i" in text or "any advice" in text)
            else:
                x = -1.0 + 0.1 * total_uc
            p = round(_sigmoid(x), 4)
            answers[qid] = {"type": "noul", "noul": p, "confidence": max(p, 1 - p)}
        elif t == "choice":
            crit = q["criteria"]
            if set(crit) >= {"strong", "possible", "none"}:
                la = math.log1p(ai)
                scores = {"strong": -4.0 + 1.3 * la + 0.4 * evidence, "possible": 0.2 + 0.3 * la,
                          "none": 2.5 - 0.9 * la}
                scores = {k: scores.get(k, -5.0) for k in crit}
            else:
                scores = {k: 1.2 * math.log1p(uc_hits.get(k, 0)) for k in crit}
                if "none" in crit:
                    scores["none"] = 2.0 - 0.8 * evidence
            probs = _softmax(scores)
            best = max(probs, key=probs.get)
            answers[qid] = {"type": "choice", "choice": best, "probabilities": probs, "confidence": probs[best]}
        else:  # score
            levels = q["criteria"]
            n = len(levels)
            if qid == "author_seniority":
                center = {"OWNER": n - 1, "MEMBER": n - 1, "COLLABORATOR": n - 1.3,
                          "CONTRIBUTOR": 1.0}.get(assoc, 0.3)
            else:
                center = min(n - 1, 0.7 * evidence)
            weights = {str(i): math.exp(-((i - center) ** 2) / 0.8) for i in range(n)}
            z = sum(weights.values())
            probs = {k: round(v / z, 4) for k, v in weights.items()}
            exp = sum(int(k) * v for k, v in probs.items())
            answers[qid] = {"type": "score", "score": round(exp, 3), "legend": list(levels),
                            "probabilities": probs, "confidence": max(probs.values())}

    # Token count estimate (~4 chars/token) so the usage panel still has a shape.
    tokens = max(1, len(json.dumps({"state": state, "questions": questions})) // 4)
    return DrexResult(answers=answers, input_tokens=tokens, latency_ms=(time.perf_counter() - t0) * 1000,
                      cost_usd=tokens * settings.drex_price_per_m_input / 1_000_000,
                      source="simulated", model="simulated-heuristic")
