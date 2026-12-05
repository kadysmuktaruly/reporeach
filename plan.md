# plan.md — RepoReach: GitHub → Drex user acquisition tool (MVP)

> Build plan for Claude Code. Read the whole file before writing code.
> Context: this is Part 1 of a take-home task for a Growth role at **Nace AI**. Evaluators care about
> **creativity, resourcefulness, independent thinking and execution** more than polished code or design.
> Keep it simple, working, and demoable. Prefer boring, reliable choices.

---

## 1. What we are building (one paragraph)

A small web app where a growth teammate pastes **any public GitHub repo** (e.g. `BerriAI/litellm`,
`infiniflow/ragflow`, `ClickHouse/ClickHouse`). The app collects the repo's contributors and open PRs,
uses **Drex (Nace AI's own decision model)** to decide which PRs/people are working on
"decision-shaped" problems that Drex could solve, generates short, human, PR-specific email and
GitHub-comment drafts, and puts them in a review dashboard where the team edits, approves, rejects
and tracks outreach. **Nothing is ever sent: dry-run mode is the default and the only mode in the MVP.**

## 2. Core product insight (must be visible in the demo)

**Drex** is a family of *decision models*: you send a `state` (text/JSON) and typed `questions`
(yes/no, choice, score) and it returns a **probability for every option** in one forward pass,
no generated text. It's cheap (≈ $0.04 per 1M input tokens, output free) and fast (~0.2s).
Nace positions it for routing, tool selection, reranking, classification, and policy/guardrail checks.

So:
1. **Who to target:** developers whose code makes a choice from a known set of options using a big,
   slow, expensive LLM call (model routing, intent classification, reranking, tool selection,
   moderation/guardrails, agent next-action). That's exactly what Drex replaces.
2. **The tool dogfoods Drex.** "Is this PR a Drex fit? Which use case? How strong?" is itself a
   decision task, so **all classification/scoring in the app runs on Drex**. A generative LLM is used
   **only** to write the message drafts. The dashboard shows how many Drex calls were made, tokens,
   total cost and latency, so the demo proves Drex is cheap and fast on a real workload.

## 3. Scope

### In scope (MVP)
- Input: any public GitHub repo (`owner/repo` or full URL).
- Collect: repo metadata, README, dependency files, open PRs (title, body, labels, changed file paths,
  small diff excerpt), PR authors, public profile contact fields.
- Repo-level fit check with Drex → stop early when the repo is a non-fit (shows judgment).
- PR-level fit classification with Drex → use case + strength + priority.
- Lead (person) aggregation and ranking; drop most people.
- Draft generation (email + GitHub comment) with an LLM, using editable templates.
- Dashboard: run a repo, leads table, review queue (edit/approve/reject), templates, outreach log
  with funnel stats, Drex usage/cost panel.
- **Dry-run "send":** approved messages are written to an outbox log with status `dry_run_sent`;
  no email, no GitHub write calls anywhere in the code.
- Offline **demo mode** with cached fixtures so the demo never breaks on rate limits or missing keys.

### Out of scope
- Real sending (email/SMTP, GitHub comments). Do not import an SMTP lib or call any GitHub write endpoint.
- Auth/users, deployment, pretty design.
- Reddit/Discord implementation (design the interface + stub; see §11).

## 4. Tech stack

- **Python 3.11+**
- **Streamlit** for the dashboard (multi-page app).
- **httpx** for GitHub REST API + Drex API (simple, explicit; no heavy SDKs).
- **SQLite** via the stdlib `sqlite3` (single file `data/reporeach.db`). Keep the schema tiny.
- **Anthropic API** (Claude) for drafts. Make the drafting provider swappable via env: `anthropic`
  or `openrouter` (OpenAI-compatible). If no key, fall back to a deterministic template filler so the
  app still works.
- `python-dotenv` for config. `pytest` for a handful of tests.

## 5. Configuration (.env.example)

```
GITHUB_TOKEN=            # fine-grained PAT, public read-only. Raises limit from 60 to 5000 req/hr.
DREX_API_KEY=
DREX_BASE_URL=           # see §6.1, verify before coding
DREX_ENDPOINT_PATH=      # e.g. /v1/systemone or /v1/decisions depending on provider
DREX_MODEL=nace-ai/drex-v1.5
DRAFT_PROVIDER=anthropic # anthropic | openrouter | template
ANTHROPIC_API_KEY=
ANTHROPIC_MODEL=         # current Sonnet-class model id
OPENROUTER_API_KEY=
DEMO_MODE=false          # true = read GitHub + Drex results from fixtures/, no network
MAX_PRS=40
MAX_LEADS=10
```

## 6. Drex integration

### 6.1 Endpoint (verify first, Milestone 0)
Drex is served over the TypeSafe "System One" contract. Known access paths:
- **Nace hosted:** docs at https://console.nace.ai/docs (API reference under `/docs/drex/api-reference/`,
  keys at `console.nace.ai/dashboard/api-keys`, new accounts get small signup credit). Bearer auth.
  Path is `POST /v1/systemone`. **Confirm the base URL and model IDs from the docs.**
- **DeepInfra:** `POST https://api.deepinfra.com/v1/decisions`, `Authorization: Bearer <key>`,
  model `nace-ai/drex-v1.5` (same body shape as below).
- **OpenRouter** also lists `nace-ai/drex-v1.5`; check its decisions endpoint in OpenRouter docs.

Implement one `DrexClient` with `base_url`, `path`, `model`, `api_key` from env so switching
providers is config only.

### 6.2 Request/response shape (confirmed from provider docs)
Request:
```json
{
  "model": "nace-ai/drex-v1.5",
  "state": "<string | array | object>",
  "questions": {
    "is_urgent":  {"type": "noul",   "instructions": "Does this convey urgency?"},
    "department": {"type": "choice", "instructions": "Which team should handle this?",
                   "criteria": {"billing": "Payments", "technical": "Bugs", "sales": "Pricing"}},
    "frustration":{"type": "score",  "instructions": "How frustrated is the customer?",
                   "criteria": ["Calm", "Frustrated", "Very angry"]}
  }
}
```
Rules: 1–64 questions per call; `noul` = yes/no (optional `criteria` with `true`/`false` keys);
`choice` needs `criteria` object with 2–52 entries (key → description); `score` needs `criteria`
array with 2–10 ordered levels.

Response:
```json
{
  "answers": {
    "is_urgent":  {"type": "noul", "noul": 0.93},
    "department": {"type": "choice", "choice": "billing",
                   "probabilities": {"billing": 0.88, "technical": 0.10, "sales": 0.02},
                   "confidence": 0.88},
    "frustration":{"type": "score", "score": 1.67,
                   "legend": {"0": "Calm", "1": "Frustrated", "2": "Very angry"},
                   "probabilities": {"0": 0.04, "1": 0.25, "2": 0.71}, "confidence": 0.45}
  },
  "usage": {"input_tokens": 96, "output_tokens": 3}
}
```

### 6.3 Drex usage tracking
Every Drex call logs to `drex_calls`: timestamp, purpose (`repo_fit` | `pr_fit` | `lead_rank`),
input_tokens, latency_ms, estimated_cost_usd (= input_tokens × price per token from config),
raw answers JSON. The dashboard shows totals per run, e.g. *"142 Drex decisions · 61k tokens ·
$0.0024 · median 210 ms"*.

**Optional comparison (nice to have, strong demo moment):** a toggle runs the same PR-fit
question through the drafting LLM on 10 PRs and shows cost + latency side by side vs Drex, and
agreement rate. If time is short, skip it and show only Drex numbers.

## 7. Pipeline

```
repo input → Collect → Repo fit (Drex) → PR fit (Drex) → Lead aggregation & rank → Draft (LLM) → Review queue → Dry-run outbox
```

### 7.1 Collect (`collectors/github.py`)
GitHub REST API, read-only, authenticated with `GITHUB_TOKEN`:
- `GET /repos/{o}/{r}`: description, topics, language, stars.
- `GET /repos/{o}/{r}/readme`: decode, keep first ~6k chars.
- Dependency files if present (`pyproject.toml`, `requirements.txt`, `package.json`): only to
  detect AI libs (openai, anthropic, litellm, langchain, llama_index, transformers, vllm, etc.).
- `GET /repos/{o}/{r}/pulls?state=open&per_page=…`: up to `MAX_PRS`, newest first.
- For each PR: `GET /pulls/{n}/files`: file paths + a **truncated patch excerpt**
  (cap ~3k chars per PR, prioritise files whose path/patch matches decision keywords).
- For each unique PR author: `GET /users/{login}`: name, company, blog, location, bio,
  `twitter_username`, **public profile `email` only**.

**Careful-collection rules (implement all of them):**
- Skip bots (`type == "Bot"`, logins ending in `[bot]`, dependabot, renovate, etc.).
- Contact info = only fields the user chose to make public on their profile (`email`, `blog`,
  `twitter_username`). Do **not** harvest emails from commit metadata. If no public email,
  the lead gets a GitHub-comment draft only and `contact_status = "no_public_email"`.
- Respect rate limits: read `X-RateLimit-Remaining`, back off and stop gracefully; cache every
  GitHub response on disk (`cache/` keyed by URL) so re-runs cost nothing.
- Caps: `MAX_PRS`, `MAX_LEADS` per run, one lead per person across all runs (dedupe by login).
- `do_not_contact` table: logins/emails here are never drafted. UI button to add one.
- Store only what the pipeline needs; a "Purge run data" button deletes a run's people data.
- A banner on the Run page: *"Collects public GitHub data. Check GitHub's Acceptable Use Policies
  and applicable law (e.g. CAN-SPAM/GDPR) before any real outreach. This MVP is dry-run only."*

### 7.2 Repo fit (`scoring/repo_fit.py`, Drex, one call)
State: repo name, description, topics, language, detected AI dependencies, README excerpt.
Questions:
- `repo_fit` (choice): `strong`: builds LLM/agent/RAG/routing/search/moderation systems;
  `possible`: general software with some AI/ML features or users who build AI apps;
  `none`: no plausible decision-model use.
- `uses_llms` (noul): "Does this project call or serve LLMs?"
- Five `noul` use-case flags: `llm_routing`, `tool_selection`, `reranking`,
  `classification_triage`, `guardrails_policy`.

If `repo_fit == none` with confidence ≥ 0.7: stop, show *"Low fit, no outreach recommended"* plus
probabilities. This is a feature: the demo should show it on a non-AI repo.

### 7.3 PR fit (`scoring/pr_fit.py`, Drex, one call per PR, batched concurrently)
Cheap keyword pre-signal (not a filter, just extra context in state):
`route|router|routing|fallback|classif|intent|rerank|rank|retriev|guardrail|moderat|policy|tool_choice|tool selection|agent|llm|prompt|embedding|triage|label`.

State (JSON): repo summary (from 7.2), PR title, body (trimmed), labels, changed file paths,
patch excerpt, keyword hits.

Questions:
- `drex_fit` (noul): "Does this PR implement or change code that picks one option from a known set
  (e.g. which model, which tool, which document, which category, allow/deny), where a fast decision
  model could replace or augment an LLM call or heuristic?"
- `use_case` (choice): `llm_routing`, `tool_selection`, `reranking`, `classification_triage`,
  `guardrails_policy`, `agent_next_action`, `none`, each with a one-line description.
- `fit_strength` (score): `["No fit", "Tangential", "Plausible", "Direct fit"]`.
- `author_seniority` (score, optional): from PR context, how central is this author:
  `["Drive-by", "Regular contributor", "Core maintainer"]`. (Combine with GitHub `author_association`.)

Store all probabilities. A PR qualifies if `drex_fit ≥ 0.6` **and** `fit_strength ≥ 2`.

### 7.4 Lead aggregation & ranking (`scoring/leads.py`)
Group qualifying PRs by author. Lead score (simple, documented in code):
`score = max(drex_fit × fit_strength/3) + 0.15·(number of qualifying PRs, capped at 3) + 0.1·is_maintainer + 0.05·has_public_contact`.
Keep top `MAX_LEADS`. Every lead stores its **best PR** (the one the message will reference).
Show the funnel on the run page: `contributors seen → PRs analysed → PRs qualified → leads kept`.

### 7.5 Drafting (`drafting/generate.py`, LLM)
For each lead, generate:
1. **Email** (only if public email): subject + body.
2. **GitHub comment draft**: short, useful-first, readable as a peer comment.

Prompt inputs: lead name/login, repo, best PR (number, title, 1–2 sentence summary of what it does),
detected `use_case`, the specific file/function if found, the chosen template, Drex facts.

Writing rules (put in the system prompt and enforce with a post-check):
- Email ≤ 120 words, comment ≤ 70 words. Plain text. No emojis, no "I hope this finds you well",
  no "revolutionary", "game-changing", "leverage", "synergy".
- First sentence references the **specific PR** (number + what it does) and shows we understood it.
- One concrete, technical suggestion of where Drex fits (e.g. *"the fallback choice in `router.py`
  is a 4-way pick: Drex returns a calibrated probability per option in ~200 ms"*).
- One honest proof point max (cost/latency/open weights). No invented benchmarks; use only facts from
  a `drex_facts.yaml` file the team maintains.
- Soft CTA (offer a benchmark on their cases, or a link), never a call booking in the first message.
- Email ends with a one-line opt-out ("If this isn't useful, tell me and I won't follow up.").
- Comment must add value on its own even if the reader ignores Drex; never a pure ad.
- Post-check: length, banned words, PR number present. On failure, regenerate once, then flag
  `needs_edit`.

Templates live in the DB with variables:
`{first_name} {repo} {pr_number} {pr_title} {pr_summary} {use_case} {drex_angle} {proof_point} {cta}`.
Seed 3 templates: **"Benchmark offer"** (value-first), **"Short technical note"**, **"Maintainer
integration idea"** (for core maintainers: suggest Drex as an optional backend/integration).

`DRAFT_PROVIDER=template` fills templates without an LLM (deterministic fallback).

### 7.6 Review & tracking
Statuses: `draft → needs_edit → approved → dry_run_sent → (manual) replied | not_interested`,
plus `rejected`. Every status change is logged with timestamp. "Send" on approved items writes to
`outbox` and a `outbox/YYYY-MM-DD.jsonl` file with the exact email/comment that *would* be sent
(to, subject, body, channel, target URL). Bulk approve/reject supported.

## 8. Dashboard (Streamlit pages)

1. **Run**: repo input, caps, provider info, demo-mode toggle, compliance banner, progress per stage,
   repo-fit verdict with probability bars, funnel numbers, Drex usage for the run.
2. **Leads**: table: login, name, company, best PR (link), use case, fit strength, lead score,
   contact available, status. Filters by run/use case/status. Click → detail with all PRs and
   Drex probabilities ("why this lead").
3. **Review queue**: one card per draft: context on the left (PR title, link, use case, Drex
   probabilities), editable draft on the right; buttons Approve / Reject / Regenerate / Do not contact;
   template switcher.
4. **Templates**: list, create, edit, delete; live preview against a sample lead.
5. **Outreach log**: dry-run outbox, status timeline, funnel chart (leads → drafted → approved →
   dry-run sent → replied), manual status updates (simulate replies).
6. **Drex usage**: calls, tokens, cost, latency histogram, per-purpose breakdown, optional
   Drex-vs-LLM comparison table.

## 9. Data model (SQLite)

```
runs(id, repo, started_at, finished_at, repo_fit, repo_fit_probs_json, stats_json)
prs(id, run_id, number, title, url, author_login, author_association, labels_json, files_json,
    keyword_hits_json, drex_answers_json, drex_fit, use_case, fit_strength, qualified)
people(login PK, name, company, blog, twitter, public_email, location, bio, fetched_at)
leads(id, run_id, login, score, best_pr_id, contact_status, status)
drafts(id, lead_id, channel, subject, body, template_id, provider, checks_json, status, updated_at)
templates(id, name, channel, body, created_at, updated_at)
events(id, entity, entity_id, from_status, to_status, note, at)
outbox(id, draft_id, channel, to_addr, target_url, subject, body, dry_run, at)
drex_calls(id, run_id, purpose, input_tokens, latency_ms, cost_usd, answers_json, at)
do_not_contact(value PK, kind, reason, at)
```

## 10. Project structure

```
reporeach/
  app.py                     # Streamlit entry (Run page)
  pages/2_Leads.py 3_Review.py 4_Templates.py 5_Outreach_Log.py 6_Drex_Usage.py
  core/config.py db.py models.py cache.py
  collectors/base.py         # Source interface (see §11)
  collectors/github.py
  collectors/reddit_stub.py  collectors/discord_stub.py
  scoring/drex_client.py repo_fit.py pr_fit.py leads.py
  drafting/generate.py prompts.py checks.py drex_facts.yaml
  outreach/outbox.py         # dry-run only
  fixtures/                  # cached GitHub + Drex responses for 3 demo repos
  tests/test_drex_client.py test_leads.py test_checks.py test_no_send.py
  .env.example  requirements.txt  README.md
```

`tests/test_no_send.py` asserts no module imports smtplib/sendgrid and no code path issues
POST/PATCH to `api.github.com`. Nice signal for evaluators.

## 11. Reddit & Discord (design + stub, not full build)

Abstract the pipeline behind a `Source` interface:
```python
class Source:
    def collect(self, target: str) -> list[Signal]: ...   # Signal = {author, text, url, context, created_at}
```
GitHub produces Signals from PRs. Other sources plug into the same Drex fit → lead → draft → review flow.

- **Reddit** (r/LocalLLaMA, r/LangChain, r/MachineLearning, r/LLMDevs): listen for posts/comments like
  "my agent picks the wrong tool", "LLM classification too slow/expensive", "how do I route between
  models". Use the official Reddit API (OAuth, read-only). Drex questions: `is_decision_problem`,
  `use_case`, `asking_for_help` (noul). Output: a **helpful public reply draft** that answers the
  question first and mentions Drex only when relevant, with disclosure ("I work at Nace"). No DMs.
- **Discord** (LiteLLM, LangChain, Ollama, Hugging Face servers): only servers we've joined
  legitimately, via a bot the server admins approve, or manual export of #help channels. Same
  classification; output is a reply draft for a human team member to post. Respect each server's
  self-promotion rules.
- Ship `reddit_stub.py` returning 3 fixture posts so the Review queue can show one Reddit-style
  draft in the demo. Explain the rest in README.

## 12. Milestones (build in this order, keep each runnable)

- **M0: Verify APIs (30 min).** Read console.nace.ai docs; confirm Drex base URL, path, model IDs,
  auth. Write `scripts/drex_smoke.py` that sends the §6.2 example and prints the answer + latency.
  Same for GitHub (fetch one repo). Stop and report if Drex access fails; then use DeepInfra or
  OpenRouter as the provider.
- **M1: Collector + cache + DB.** `python -m reporeach.collect BerriAI/litellm` stores PRs/people.
- **M2: Drex scoring.** Repo fit + PR fit + leads; CLI prints a ranked lead table and the funnel.
- **M3: Drafting.** Templates, LLM drafts, checks, template fallback.
- **M4: Dashboard.** All six pages wired to the DB; dry-run outbox.
- **M5: Demo mode + fixtures.** Record fixtures for 3 repos: strong fit (`BerriAI/litellm`),
  medium (`infiniflow/ragflow`), low (a non-AI repo, e.g. a CSS/UI library or `ClickHouse/ClickHouse`,
  whichever Drex actually rates lower). `DEMO_MODE=true` replays them with no network.
- **M6: Polish for demo.** README (setup in ≤5 commands, architecture diagram in Mermaid, design
  decisions, compliance notes, Reddit/Discord section, what I'd do next), tests pass.
- **Optional M7:** Drex-vs-LLM comparison; Reddit stub in the review queue.

## 13. Acceptance criteria

- Any public repo works end-to-end in under ~3 minutes for 40 PRs.
- A non-AI repo is stopped at repo fit with a clear "low fit" verdict.
- Every draft references a real PR number + specific detail; passes length/banned-word checks.
- No code path can send email or write to GitHub; outbox shows exactly what would be sent.
- Drex usage panel shows calls, tokens, cost, latency for each run.
- Demo mode works with no API keys.

## 14. Demo script (2–3 min screen recording)

1. Compliance banner + one sentence: "dry-run only; collects only public profile data; GitHub's AUP
   restricts unsolicited outreach, so real use would need opt-in-friendly channels; see README."
2. Run `BerriAI/litellm` → funnel (e.g. 40 PRs → 9 qualified → 6 leads), repo-fit probabilities.
3. Open a lead → show the PR, Drex use case + probabilities ("why this person").
4. Review queue: read one email aloud-ish; edit a line; approve; reject a weak one; mark one
   do-not-contact.
5. Outreach log: dry-run outbox entry + funnel.
6. Drex usage panel: "N decisions for $0.00X in ~200 ms each; the tool runs on the product it sells."
7. Run a low-fit repo → "no outreach recommended." Close with the Reddit draft and next steps.

## 15. Notes for Claude Code

- Keep functions small and readable; the candidate must be able to explain every module in an interview.
  Add short docstrings explaining *why*, not just *what*.
- Don't over-engineer: no async frameworks beyond a simple thread pool / `httpx` concurrency for PRs,
  no ORMs, no Docker unless trivial.
- Never invent Drex facts in prompts; read them from `drafting/drex_facts.yaml` (seed it from the
  public model cards: decision model, probabilities per option, ~$0.04/1M input tokens on Drex v1.5,
  output free, ~0.2 s median latency, open weights on Hugging Face `nace-ai/drex-v1.5`, Drex Router for
  per-turn model selection). Mark each with its source URL.
- When something is ambiguous, choose the simpler option and note it in README "Design decisions".
