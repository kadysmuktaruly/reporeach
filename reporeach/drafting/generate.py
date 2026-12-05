"""Draft generation: email (only with a public email) + GitHub comment per lead.

Providers:
- template    deterministic fill of the DB template (no LLM, works offline)
- anthropic   Claude writes the draft, using the template as a structure guide
- openrouter  same prompt via OpenRouter's OpenAI-compatible endpoint
- compat      same prompt via any OpenAI-compatible API (Groq, Cerebras, local Ollama...)
- gemini      same prompt via the Google Gemini API (REST, key from Google AI Studio)

Every draft goes through checks.check_draft. On failure we regenerate once with the
issues as feedback; if it still fails the draft is saved with status needs_edit.
"""
from __future__ import annotations

import os
import re
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx
import yaml

from reporeach.core import db
from reporeach.core.config import Settings
from reporeach.drafting.checks import OPT_OUT, check_draft
from reporeach.drafting.prompts import (CTAS, DREX_ANGLES, PEER_TIPS, REDDIT_ANSWERS, SYSTEM_PROMPT,
                                       USE_CASE_LABELS)
from reporeach.scoring.drex_client import USE_CASE_TERMS

FACTS_PATH = Path(__file__).with_name("drex_facts.yaml")

# USD per 1M tokens (input, output), for the cost columns and the Drex-vs-LLM comparison only.
# Anthropic: claude-sonnet-5-5 list price. Gemini: set GEMINI_PRICE_PER_M_INPUT/OUTPUT to your model's
# paid-tier price (the free tier bills nothing, but the comparison is more honest at list price).
LLM_PRICE_IN, LLM_PRICE_OUT = 2.0, 10.0


def _env_price(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


def llm_prices(provider: str) -> tuple[float, float]:
    if provider == "compat":
        return _env_price("COMPAT_PRICE_PER_M_INPUT", 0.0), _env_price("COMPAT_PRICE_PER_M_OUTPUT", 0.0)
    if provider == "gemini":
        return _env_price("GEMINI_PRICE_PER_M_INPUT", 0.30), _env_price("GEMINI_PRICE_PER_M_OUTPUT", 2.50)
    return LLM_PRICE_IN, LLM_PRICE_OUT


CHANNEL_NAMES = {"email": "cold email", "comment": "GitHub PR comment",
                 "reddit_reply": "public Reddit reply (answer the question first; disclose 'I work at Nace')"}


class _SafeDict(dict):
    def __missing__(self, key):  # leave unknown {vars} visible so the check flags them
        return "{" + key + "}"


@lru_cache(maxsize=1)
def load_facts() -> dict:
    return yaml.safe_load(FACTS_PATH.read_text("utf-8"))


def proof_point(use_case: str) -> str:
    f = load_facts()
    key = f["proof_by_use_case"].get(use_case, f["proof_by_use_case"]["default"])
    return f["facts"][key]["text"]


def facts_block() -> str:
    return "\n".join(f"- {v['text']} (source: {v['source']})" for v in load_facts()["facts"].values())


# ---------------------------------------------------------------- context

def pick_key_file(files: list[str], use_case: str) -> str:
    """The file the message will point at: the changed path that best matches the use case."""
    if not files:
        return "this change"
    terms = USE_CASE_TERMS.get(use_case, []) + ["route", "router", "classif", "rank", "guard", "agent", "tool"]
    code = [f for f in files if not re.search(
        r"(^|/)(tests?|docs?)/|(^|/)__init__\.py$|\.md$|\.lock$|\.json$|\.ya?ml$|\.txt$", f)] or files
    best = max(code, key=lambda f: sum(t in f.lower() for t in terms))
    parts = best.split("/")
    return "/".join(parts[-2:]) if len(parts) > 2 else best


BOILERPLATE = re.compile(r"handwritten|please (describe|include|provide|add)|describe (your|the) change|"
                         r"if applicable|checklist|screenshot|i have (read|added|tested)|e\.g\.|"
                         r"this pr (template|description)|sentence description")


def summarise_pr(body: str, words: int = 16) -> str:
    """First real sentence of the PR description, as a short quote. Empty if nothing usable."""
    body = re.sub(r"<!--.*?-->", "", body or "", flags=re.DOTALL)  # PR-template comments span lines
    for raw in body.splitlines():
        if raw.lstrip().startswith(("#", "- [", "* [", "|", ">")) or raw.rstrip().endswith(":"):
            continue  # headings, checklists, tables, quotes
        line = re.sub(r"[*_`\[\]]|\(http\S+\)|https?://\S+", "", raw).strip(" -")
        low = line.lower()
        if len(line) < 25 or low.startswith(("fixes", "closes", "resolves", "related", "relevant", "type",
                                             "pre-submission", "title", "changes", "cc ")) \
                or BOILERPLATE.search(low):
            continue
        sent = re.split(r"(?<=[.!?])\s", line)[0]
        w = sent.split()
        if len(w) > words:
            sent = " ".join(w[:words]).rstrip(",;:") + "..."
        return f'The description sums it up as "{sent.rstrip(".")}".'
    return ""


def first_name(person: dict | None, login: str) -> str:
    name = ((person or {}).get("name") or "").strip()
    if not name:
        return login
    first = name.split()[0]
    return first[:1].upper() + first[1:] if first.islower() else first


def lead_context(lead_id: int) -> dict[str, Any]:
    lead = db.one("SELECT * FROM leads WHERE id = ?", (lead_id,))
    pr = db.one("SELECT * FROM prs WHERE id = ?", (lead["best_pr_id"],))
    run = db.one("SELECT * FROM runs WHERE id = ?", (lead["run_id"],))
    person = db.one("SELECT * FROM people WHERE login = ?", (lead["login"],))
    return {"lead": lead, "pr": pr, "run": run, "person": person}


def template_vars(ctx: dict, template_name: str, sender: str, compact: bool = False) -> dict[str, str]:
    pr, lead, run = ctx["pr"], ctx["lead"], ctx["run"]
    uc = pr.get("use_case") or "none"
    key_file = pick_key_file(db.loads(pr.get("files_json"), []), uc)
    title = pr["title"] if len(pr["title"]) <= 70 else pr["title"][:67] + "..."
    return {
        "first_name": first_name(ctx["person"], lead["login"]),
        "repo": run["repo"],
        "pr_number": str(pr["number"]),
        "pr_title": title,
        "pr_summary": "" if compact else summarise_pr(pr.get("body") or ""),
        "use_case": USE_CASE_LABELS.get(uc, uc),
        "key_file": key_file,
        "drex_angle": DREX_ANGLES.get(uc, DREX_ANGLES["none"]).format(key_file=key_file),
        "peer_tip": PEER_TIPS.get(uc, PEER_TIPS["none"]),
        "reddit_answer": REDDIT_ANSWERS.get(uc, REDDIT_ANSWERS["none"]),
        "proof_point": "" if compact and template_name != "Benchmark offer" else proof_point(uc),
        "cta": CTAS.get(template_name, CTAS["Short technical note"]),
        "sender": sender,
        "opt_out": OPT_OUT,
    }


def fill(template: dict, vars: dict[str, str]) -> tuple[str, str]:
    subject = (template.get("subject") or "").format_map(_SafeDict(vars))
    body = template["body"].format_map(_SafeDict(vars))
    body = re.sub(r"[ \t]+\n", "\n", re.sub(r" {2,}", " ", body))
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    return subject.strip(), body


def default_template(channel: str, is_maintainer: bool, fit_strength: float) -> dict:
    name = ("Maintainer integration idea" if is_maintainer
            else "Benchmark offer" if fit_strength >= 2.5 else "Short technical note")
    t = db.one("SELECT * FROM templates WHERE name = ? AND channel = ?", (name, channel))
    return t or db.one("SELECT * FROM templates WHERE channel = ? ORDER BY id", (channel,))


# ---------------------------------------------------------------- LLM providers

def _user_prompt(channel: str, ctx: dict, vars: dict, template: dict, feedback: list[str]) -> str:
    pr = ctx["pr"]
    lines = [
        f"Write a {CHANNEL_NAMES.get(channel, channel)} for {vars['first_name']} "
        f"(@{ctx['lead']['login']}).",
        f"Repo: {vars['repo']}",
        f"PR #{pr['number']}: {pr['title']}" if pr["number"] else f"Post: {pr['title']}",
        f"PR description (trimmed): {(pr.get('body') or '')[:800]}",
        f"Changed files: {', '.join(db.loads(pr.get('files_json'), [])[:15])}",
        f"Most relevant file: {vars['key_file']}",
        f"Diff excerpt:\n{(pr.get('patch_excerpt') or '')[:1500]}",
        f"Decision use case detected by Drex: {vars['use_case']} "
        f"(drex_fit={pr.get('drex_fit', 0):.2f}, fit_strength={pr.get('fit_strength', 0):.2f}/3)",
        f"Author is a maintainer: {'yes' if ctx['lead'].get('is_maintainer') else 'no'}",
        f"Sender name: {vars['sender']}",
        "",
        "FACTS you may use (at most one):",
        facts_block(),
        "",
        "Template to follow for structure and tone (rewrite in your own words, keep it specific):",
        f"Subject: {template.get('subject', '')}" if channel == "email" else "",
        template["body"],
    ]
    if feedback:
        lines += ["", "Your previous draft failed these checks, fix them: " + "; ".join(feedback)]
    return "\n".join(l for l in lines if l is not None)


def _parse_output(channel: str, text: str) -> tuple[str, str]:
    text = text.strip()
    if channel == "email":
        m = re.match(r"(?i)subject:\s*(.+?)\n\s*\n(.*)", text, re.DOTALL)
        if m:
            return m.group(1).strip(), m.group(2).strip()
        return "", text
    return "", text


def _call_anthropic(settings: Settings, prompt: str) -> tuple[str, int, int]:
    import anthropic  # imported lazily: template mode must work without the package configured

    client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    resp = client.beta.messages.create(
        model=settings.anthropic_model,
        max_tokens=4000,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": prompt}],
        output_config={"effort": "low"},
        # Server-side refusal fallback (opt-in): if the model declines, the API reruns on a fallback model.
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError("Model declined to write this draft")
    text = "".join(b.text for b in resp.content if b.type == "text")
    return text, resp.usage.input_tokens, resp.usage.output_tokens


def _call_openai_compatible(url: str, key: str, model: str, prompt: str) -> tuple[str, int, int]:
    """Chat-completions call shared by OpenRouter and any OpenAI-compatible server."""
    r = httpx.post(url, timeout=120, headers={"Authorization": f"Bearer {key}"} if key else {},
                   json={"model": model,
                         "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                                      {"role": "user", "content": prompt}]})
    if r.status_code >= 400:
        raise RuntimeError(f"HTTP {r.status_code} from {url}: {r.text[:300]}")
    try:
        data = r.json()
    except ValueError:
        raise RuntimeError(f"Non-JSON reply from {url}: {r.text[:120]!r}") from None
    usage = data.get("usage") or {}
    return data["choices"][0]["message"]["content"], usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)


def _call_openrouter(settings: Settings, prompt: str) -> tuple[str, int, int]:
    return _call_openai_compatible("https://openrouter.ai/api/v1/chat/completions", settings.openrouter_api_key,
                                   settings.openrouter_model, prompt)


def _call_compat(settings: Settings, prompt: str) -> tuple[str, int, int]:
    return _call_openai_compatible(f"{settings.compat_base_url}/chat/completions", settings.compat_api_key,
                                   settings.compat_model, prompt)


def _call_gemini(settings: Settings, prompt: str) -> tuple[str, int, int]:
    model = settings.gemini_model.removeprefix("models/")
    r = httpx.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                   timeout=90, headers={"x-goog-api-key": settings.gemini_api_key},
                   json={"systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                         "contents": [{"role": "user", "parts": [{"text": prompt}]}]})
    if r.status_code >= 400:
        raise RuntimeError(f"Gemini HTTP {r.status_code}: {r.text[:300]}")
    data = r.json()
    cands = data.get("candidates") or []
    if not cands:
        raise RuntimeError(f"Gemini returned no candidates: {data.get('promptFeedback')}")
    parts = (cands[0].get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    if not text.strip():
        raise RuntimeError(f"Gemini returned an empty draft (finishReason={cands[0].get('finishReason')})")
    usage = data.get("usageMetadata", {})
    out_tokens = usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0)
    return text, usage.get("promptTokenCount", 0), out_tokens


def call_llm(settings: Settings, prompt: str, run_id: int | None, purpose: str) -> str:
    provider = settings.effective_draft_provider
    t0 = time.perf_counter()
    if provider == "anthropic":
        text, tin, tout = _call_anthropic(settings, prompt)
        model = settings.anthropic_model
    elif provider == "openrouter":
        text, tin, tout = _call_openrouter(settings, prompt)
        model = settings.openrouter_model
    elif provider == "compat":
        text, tin, tout = _call_compat(settings, prompt)
        model = settings.compat_model
    elif provider == "gemini":
        text, tin, tout = _call_gemini(settings, prompt)
        model = settings.gemini_model
    else:
        raise RuntimeError(f"call_llm needs an LLM provider, got {provider}")
    price_in, price_out = llm_prices(provider)
    db.insert("llm_calls", {"run_id": run_id, "purpose": purpose, "provider": provider, "model": model,
                            "input_tokens": tin, "output_tokens": tout,
                            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
                            "cost_usd": (tin * price_in + tout * price_out) / 1_000_000, "at": db.now()})
    return text


# ---------------------------------------------------------------- one draft

def write_draft(channel: str, ctx: dict, template: dict, settings: Settings) -> dict:
    """Produce subject/body/checks/provider for one channel, with one regenerate on failure."""
    provider = settings.effective_draft_provider
    pr_number = ctx["pr"]["number"]  # None for Reddit signals
    vars = template_vars(ctx, template["name"], settings.sender_name)
    feedback: list[str] = []
    subject = body = ""
    checks: dict = {}
    for attempt in range(2):
        if provider == "template":
            # "Regenerate" for templates = compact variant (drop the PR quote / extra proof point).
            v = vars if attempt == 0 else template_vars(ctx, template["name"], settings.sender_name, compact=True)
            subject, body = fill(template, v)
        else:
            try:
                out = call_llm(settings, _user_prompt(channel, ctx, vars, template, feedback),
                               ctx["run"]["id"], purpose=f"draft_{channel}")
                subject, body = _parse_output(channel, out)
            except Exception as e:  # network/key problems: fall back to the template, flag it
                subject, body = fill(template, vars)
                provider = f"template (LLM error: {type(e).__name__})"
        checks = check_draft(channel, body, pr_number, subject)
        if checks["ok"]:
            break
        feedback = checks["issues"]
    checks["attempts"] = attempt + 1
    return {"subject": subject, "body": body, "checks": checks, "provider": provider}


def generate_for_lead(lead_id: int, settings: Settings) -> list[int]:
    """Create drafts for a lead. Skips anyone on the do-not-contact list."""
    ctx = lead_context(lead_id)
    lead, person = ctx["lead"], ctx["person"] or {}
    if db.is_do_not_contact(lead["login"], person.get("public_email", "")):
        db.set_lead_status(lead_id, "do_not_contact", "skipped at drafting")
        return []
    if ctx["run"].get("source") == "reddit":
        channels = ["reddit_reply"]
    else:
        channels = ["comment"]
        if person.get("public_email"):
            channels.insert(0, "email")
    ids = []
    for channel in channels:
        tpl = default_template(channel, bool(lead.get("is_maintainer")), ctx["pr"].get("fit_strength") or 0)
        d = write_draft(channel, ctx, tpl, settings)
        status = "draft" if d["checks"]["ok"] else "needs_edit"
        did = db.insert("drafts", {"lead_id": lead_id, "channel": channel, "subject": d["subject"], "body": d["body"],
                                   "template_id": tpl["id"], "provider": d["provider"],
                                   "checks_json": db.dumps(d["checks"]), "status": status, "updated_at": db.now()})
        db.log_event("draft", did, None, status, f"generated by {d['provider']}")
        ids.append(did)
    db.set_lead_status(lead_id, "drafted")
    return ids


def regenerate(draft_id: int, settings: Settings, template_id: int | None = None) -> None:
    d = db.one("SELECT * FROM drafts WHERE id = ?", (draft_id,))
    ctx = lead_context(d["lead_id"])
    tpl = db.one("SELECT * FROM templates WHERE id = ?", (template_id or d["template_id"],))
    out = write_draft(d["channel"], ctx, tpl, settings)
    new_status = "draft" if out["checks"]["ok"] else "needs_edit"
    db.update("drafts", draft_id, {"subject": out["subject"], "body": out["body"], "template_id": tpl["id"],
                                   "provider": out["provider"], "checks_json": db.dumps(out["checks"]),
                                   "status": new_status, "updated_at": db.now()})
    db.log_event("draft", draft_id, d["status"], new_status, f"regenerated with '{tpl['name']}'")


def save_edit(draft_id: int, subject: str, body: str) -> dict:
    """Human edit: re-run the checks so the reviewer sees if the edit broke a rule."""
    d = db.one("SELECT d.*, p.number AS pr_number FROM drafts d JOIN leads l ON l.id = d.lead_id "
               "LEFT JOIN prs p ON p.id = l.best_pr_id WHERE d.id = ?", (draft_id,))
    checks = check_draft(d["channel"], body, d["pr_number"], subject)
    db.update("drafts", draft_id, {"subject": subject, "body": body, "checks_json": db.dumps(checks),
                                   "updated_at": db.now()})
    db.log_event("draft", draft_id, d["status"], d["status"], "edited by reviewer")
    return checks
