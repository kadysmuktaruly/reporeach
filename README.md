# RepoReach: find developers who need Drex, using Drex

Paste a public GitHub repo. RepoReach reads its open PRs, asks **Drex** which ones change code that
*picks one option from a known set* (model routing, tool selection, reranking, classification,
guardrails, agent next step), ranks the people behind them, and drafts short, PR-specific emails and
GitHub comments for a human to review. **Nothing is ever sent: dry-run is the only mode.**

The tool dogfoods the product: every classification and scoring step is a Drex decision. A generative
LLM is used only to write the drafts. The Drex usage page shows calls, tokens, cost and latency per run.

## Demo

[**Watch the 1:42 demo with voiceover**](demo/reporeach_demo.mp4): a live run on `BerriAI/litellm` (40 PRs
checked, 2 relevant, 1 person, 41 Drex decisions for $0.0024), then review, approve and the usage page.
The script is in [`demo/voiceover_script.md`](demo/voiceover_script.md); the lead's name, GitHub handle and email are blurred.

## Setup (5 commands)

```bash
python3.11 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env                      # add GITHUB_TOKEN, DREX_API_KEY and one message-writer key (Groq/compat, Anthropic, Gemini or OpenRouter)
.venv/bin/streamlit run reporeach/app.py  # dashboard; turn on "Test mode" in the sidebar to run offline
.venv/bin/python -m pytest -q             # 30 tests, offline
```

CLI: `python -m reporeach.run BerriAI/litellm` prints the repo fit, the funnel and a ranked lead
table (`--demo` replays fixtures, `--no-drafts` skips drafting). `python -m reporeach.collect owner/repo`
only collects.

**Without keys:** demo mode works for `BerriAI/litellm` (strong fit), `infiniflow/ragflow` and
`twbs/bootstrap` (low fit, stopped at the repo check). Without a `DREX_API_KEY`, scores come from a
local **simulated** stand-in (a keyword heuristic). It is labelled "SIMULATED, not Drex" everywhere
in the UI and the DB. After adding a key, run `scripts/record_fixtures.py` to replace the demo
fixtures with real Drex answers.

## How it works

```mermaid
flowchart LR
    A[repo input] --> B[Collect repo meta<br/>README, deps, topics]
    B --> C{Repo fit<br/>1 Drex call}
    C -- none, conf ≥ 0.7 --> X[Stop: no outreach,<br/>no people data collected]
    C -- strong / possible --> D[Collect open PRs,<br/>files, diff excerpts,<br/>public profiles]
    D --> E[PR fit<br/>1 Drex call per PR,<br/>4 questions, concurrent]
    E --> F[Leads<br/>group by author, rank,<br/>keep top N]
    F --> G[Drafts<br/>LLM or template,<br/>post-checks]
    G --> H[Review queue<br/>edit / approve / reject]
    H --> I[Dry-run outbox<br/>DB + JSONL]
    R[Reddit stub] -. same Source interface .-> E
```

| Stage | Drex questions | Rule |
|---|---|---|
| Repo fit | `repo_fit` (choice: strong/possible/none), `uses_llms`, five use-case flags (noul) | Stop if `none` with confidence ≥ 0.7 |
| PR fit | `drex_fit` (noul), `use_case` (choice, 7 options), `fit_strength` (score 0-3), `author_seniority` (score 0-2) | Qualifies if `drex_fit ≥ 0.4` and `fit_strength ≥ 1` |
| Lead | none (arithmetic) | `max(drex_fit·strength/3) + 0.15·min(#PRs,3) + 0.10·maintainer + 0.05·public contact` |
| Reddit post | `is_decision_problem`, `use_case`, `asking_for_help` | Helpful public reply draft with disclosure |

Dashboard: three steps in the sidebar. **1. Find people** (paste a repo, plain-language verdict,
the people found and why), **2. Review messages** (edit, approve or skip each draft; approved ones show a
copy box and an "Open the pull request" / "Open in mail app" button; you post it yourself and click "Mark as
sent"), **3. Sent** (replies, not interested, never-contact list). Under **Advanced**: Lead details (every
PR with its Drex probabilities), Message templates (edit with live preview) and Drex usage & cost (latency,
tokens, optional Drex-vs-LLM comparison). Test mode (recorded data, no keys) is in the sidebar.

## Project layout

```
reporeach/
  app.py, views/            Streamlit: app.py = navigation, views/ = pages, ui.py shared helpers
  pipeline.py               orchestration; run.py / collect.py are CLIs
  core/                     config, SQLite schema + helpers, disk cache, dataclasses
  collectors/               base.Source, github.py, reddit_stub.py, discord_stub.py
  scoring/                  drex_client.py, repo_fit.py, pr_fit.py, leads.py, compare.py
  drafting/                 generate.py, prompts.py (templates + copy), checks.py, drex_facts.yaml
  outreach/outbox.py        dry-run only
  fixtures/                 recorded GitHub responses for the 3 demo repos + fictional Reddit posts
scripts/                    drex_smoke.py (M0), record_fixtures.py
tests/                      drex client, leads, checks, no-send guarantee, demo pipeline end-to-end
```

## Design decisions

- **Repo fit runs before PR collection.** The plan had collect → repo fit. Moving the check first means a
  non-AI repo costs about 6 GitHub calls and 1 Drex call, and **no personal data is collected at all**.
- **Drex endpoint: Nace hosted by default.** On console.nace.ai, `drex-v1.5` is a retired ID that is
  now served by `drex-max-v1.2` ($0.03/1M input tokens). The default is therefore the pinned
  `drex-max-v1.2` at `https://console.nace.ai/v1/systemone`. DeepInfra and OpenRouter (open-weights
  `nace-ai/drex-v1.5`, $0.04/1M) are a config change, shown in `.env.example`. The client checks
  questions against the strictest provider limits (≤64 questions, 2-52 choices, 2-10 score levels),
  so the same questions work everywhere.
- **Provider differences are normalised** (score legend as list or object, noul confidence missing).
  Requests retry on 429/5xx using `retry-after(-ms)`.
- **Simulated Drex instead of a broken demo.** No Drex key was available while building this, so a
  transparent keyword heuristic stands in and is labelled everywhere. Real numbers need a key. I
  preferred that to inventing Drex outputs.
- **Facts are data, not prompt text.** Drafts may only use claims from `drafting/drex_facts.yaml`,
  and each claim has a source URL. Two claims from the brief were left out because I could not
  confirm them: "~0.2 s median latency" (the HF card reports 0.65 s for 8k-32k contexts) and a
  product called "Drex Router" (the docs have a `/v1/route` endpoint instead).
- **Templates work without an LLM.** `DRAFT_PROVIDER=template` fills the same templates
  deterministically. With an LLM, the template guides structure and the same post-checks apply
  (≤120/70 words, banned words, no emoji, PR number present, opt-out line, disclosure). A failed
  draft is regenerated once (for templates, a compact variant); after that it is marked `needs_edit`.
- **Drafting model.** The default is `claude-sonnet-5-5` with low effort and server-side refusal
  fallbacks enabled; this is configurable via `ANTHROPIC_MODEL`. Output is short, so a Sonnet-class
  model is enough.
- **One lead per person across all runs** (unique `leads.login`). Re-running a repo only surfaces
  new people.
- **SQLite with short-lived connections**, so Drex calls from the thread pool can log safely. There is
  no ORM. Reddit posts reuse the `prs` table as generic signals (`number` is NULL), which keeps the
  schema at the ten tables in the plan plus `llm_calls` and `compare_results`.
- **Small schema additions:** `prs.body` / `patch_excerpt` (needed for drafts), `templates.subject`,
  `drex_calls.source` / `model` (to label live vs recorded vs simulated).

## Careful collection and compliance

- Read-only GitHub REST (GETs only). `GitHubClient` has a single public method, `get`, and
  `tests/test_no_send.py` checks that no module imports an email or GitHub SDK and that no code path
  issues POST, PATCH, PUT or DELETE to GitHub.
- Bots are skipped. Contact info comes only from **public profile fields** (`email`, `blog`,
  `twitter_username`). Emails are never harvested from commits. People without a public email get
  only a GitHub-comment draft.
- Rate limits: the client reads `X-RateLimit-Remaining`, backs off, and stops gracefully. Every
  response is cached on disk, trimmed to the fields the pipeline uses.
- Caps on PRs and leads per run, a do-not-contact list (checked at ranking, drafting and sending),
  and a "Purge run data" button.
- **Dry-run only.** GitHub's Acceptable Use Policies restrict unsolicited promotional content in
  issues and PRs, and email outreach is subject to CAN-SPAM/GDPR. Real use would need opt-in-friendly
  channels and a legal review. Comment drafts are written to be useful on their own and always
  disclose "I work at Nace AI".

## Reddit and Discord (designed, stubbed)

Every channel implements `Source.collect(target) -> list[Signal]`, so it feeds the same
Drex fit → lead → draft → review flow.

- **Reddit** (r/LocalLLaMA, r/LangChain, r/MachineLearning, r/LLMDevs): official API, OAuth,
  read-only. The source listens for posts like "my agent picks the wrong tool" or "LLM classification
  is too slow". Drex asks `is_decision_problem`, `use_case` and `asking_for_help`. The output is a
  **public reply that answers the question first** and mentions Drex only with the disclosure
  "I work at Nace". No DMs. `collectors/reddit_stub.py` replays three **fictional** sample posts, and
  two of them produce reply drafts in the review queue (Run page → "Other sources").
- **Discord** (LiteLLM, LangChain, Ollama, Hugging Face servers): only servers joined legitimately,
  through an admin-approved bot or a manual export of #help channels. The questions are the same,
  and a human team member posts the reply, following each server's self-promotion rules.

## What I would do next

1. Get a Drex key, record real fixtures, and calibrate the 0.4 / 1.0 thresholds on about 50
   hand-labelled PRs.
2. Run the Drex-vs-LLM comparison on a larger sample and publish the cost, latency and agreement table.
3. Use Drex for lead ranking too: one call per lead that answers "is this person likely to adopt it?",
   instead of the hand-tuned formula.
4. Add opt-in channels first: GitHub Discussions in Nace's own repos, docs feedback, and community
   replies. Keep cold email last and legally reviewed.
5. Reddit API integration behind the same `Source`, with a per-subreddit rule config.
