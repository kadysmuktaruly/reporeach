"""GitHub collector: read-only REST calls, cached on disk, rate-limit aware.

Careful-collection rules (plan §7.1) live here:
- only GET requests, nothing ever written to GitHub;
- bots are skipped;
- contact info = public profile fields only (never commit metadata emails);
- every response is cached so re-runs cost nothing; demo mode reads fixtures only.
"""
from __future__ import annotations

import base64
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx

from reporeach.collectors.base import Source
from reporeach.core.cache import DiskCache
from reporeach.core.config import CACHE_DIR, FIXTURES_DIR, Settings
from reporeach.core.models import Person, PullRequest, Signal

API = "https://api.github.com"

DECISION_KEYWORDS = re.compile(
    r"route|router|routing|fallback|classif|intent|rerank|rank|retriev|guardrail|moderat|policy|"
    r"tool_choice|tool selection|agent|llm|prompt|embedding|triage|label",
    re.IGNORECASE,
)

AI_LIBS = ["openai", "anthropic", "litellm", "langchain", "llama_index", "llama-index", "transformers",
           "vllm", "sentence-transformers", "sentence_transformers", "cohere", "mistralai",
           "google-generativeai", "ollama", "tiktoken", "dspy", "instructor", "haystack",
           "@ai-sdk", "ai", "@anthropic-ai/sdk", "langgraph", "crewai", "autogen", "semantic-kernel"]

DEP_FILES = ["pyproject.toml", "requirements.txt", "package.json"]
BOT_LOGINS = {"dependabot", "renovate", "github-actions", "pre-commit-ci", "codecov", "mergify",
              "allcontributors", "snyk-bot", "greenkeeper", "imgbot", "stale", "copilot"}

PATCH_BUDGET = 3000
README_BUDGET = 6000


class RateLimited(RuntimeError):
    """Raised when we are about to exhaust the GitHub quota; the pipeline stops gracefully."""


class DemoFixtureMissing(RuntimeError):
    """Demo mode has no recorded response for this request."""


def parse_repo(text: str) -> str:
    """Accept 'owner/repo', a github.com URL, or 'github.com/owner/repo'."""
    t = text.strip().removesuffix(".git").rstrip("/")
    m = re.search(r"github\.com[/:]([^/\s]+)/([^/\s#?]+)", t)
    if m:
        return f"{m.group(1)}/{m.group(2)}"
    if re.fullmatch(r"[\w.-]+/[\w.-]+", t):
        return t
    raise ValueError(f"Not a GitHub repo: {text!r}. Use owner/repo or a github.com URL.")


def is_bot(login: str, user_type: str = "") -> bool:
    low = (login or "").lower()
    return (user_type == "Bot" or low.endswith("[bot]") or low.endswith("-bot")
            or low.removesuffix("[bot]") in BOT_LOGINS)


class GitHubClient:
    """GET-only GitHub client. There is intentionally no post/patch/put/delete method."""

    def __init__(self, settings: Settings):
        self.s = settings
        self.cache = DiskCache(CACHE_DIR / "github")
        self.fixtures = DiskCache(FIXTURES_DIR / "github")
        self.remaining: int | None = None
        self.requests_made = 0
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                   "User-Agent": "reporeach-mvp"}
        if settings.github_token:
            headers["Authorization"] = f"Bearer {settings.github_token}"
        self._http = None if settings.demo_mode else httpx.Client(base_url=API, headers=headers, timeout=30)

    def get(self, path: str, params: dict | None = None) -> Any:
        """Return parsed JSON, or None for 404. Cached by full URL."""
        url = str(httpx.URL(API + path, params=params or {}))
        if self.s.demo_mode:
            hit = self.fixtures.get(url)
            if hit is None:
                raise DemoFixtureMissing(url)
            return hit["body"]
        hit = self.cache.get(url) or self.fixtures.get(url)
        if hit is not None:
            return hit["body"]
        if self.remaining is not None and self.remaining < 5:
            raise RateLimited("GitHub rate limit nearly exhausted; stopping early. Add GITHUB_TOKEN or wait.")

        for attempt in range(3):
            r = self._http.get(path, params=params)
            self.requests_made += 1
            rem = r.headers.get("X-RateLimit-Remaining")
            if rem is not None:
                self.remaining = int(rem)
            if r.status_code in (403, 429) and (self.remaining == 0 or "rate limit" in r.text.lower()):
                reset = int(r.headers.get("X-RateLimit-Reset", "0"))
                wait = max(0, reset - int(time.time()))
                if wait <= 20 and attempt < 2:
                    time.sleep(wait + 1)
                    continue
                raise RateLimited(f"GitHub rate limit hit (resets in {wait}s).")
            if r.status_code >= 500 and attempt < 2:
                time.sleep(1.5 * (attempt + 1))
                continue
            break

        if r.status_code == 404:
            body = None
        elif r.status_code >= 400:
            r.raise_for_status()
        else:
            body = r.json()
        record = {"url": url, "status": r.status_code, "body": slim(path, body)}
        self.cache.set(url, record)
        if self.s.record_fixtures:
            self.fixtures.set(url, record)
        return record["body"]


# Keep only the fields the pipeline reads: smaller cache/fixtures, and less personal data at rest.
_KEEP = {
    "pulls": {"number", "title", "html_url", "user", "author_association", "body", "labels", "created_at"},
    "files": {"filename", "patch", "status", "additions", "deletions"},
    "user": {"login", "type", "name", "company", "blog", "location", "bio", "twitter_username", "email"},
    "contributors": {"login", "type", "contributions"},
}


def slim(path: str, body: Any) -> Any:
    if body is None:
        return None
    if re.search(r"/pulls/\d+/files$", path):
        return [{**{k: f.get(k) for k in _KEEP["files"]}, "patch": (f.get("patch") or "")[:PATCH_BUDGET]}
                for f in body]
    if path.endswith("/pulls"):
        return [{**{k: p.get(k) for k in _KEEP["pulls"]},
                 "user": {k: (p.get("user") or {}).get(k) for k in ("login", "type")},
                 "labels": [{"name": l.get("name")} for l in p.get("labels", [])]} for p in body]
    if path.startswith("/users/"):
        return {k: body.get(k) for k in _KEEP["user"]}
    if path.endswith("/contributors"):
        return [{k: c.get(k) for k in _KEEP["contributors"]} for c in body]
    return body


@dataclass
class RepoSnapshot:
    repo: str
    meta: dict[str, Any]
    readme: str
    ai_deps: list[str]
    contributors: list[str]
    prs: list[PullRequest]
    people: dict[str, Person] = field(default_factory=dict)
    skipped_bots: int = 0
    github_requests: int = 0


def _decode_content(item: dict | None) -> str:
    if not item or item.get("encoding") != "base64":
        return ""
    try:
        return base64.b64decode(item.get("content", "")).decode("utf-8", errors="replace")
    except (ValueError, TypeError):
        return ""


def detect_ai_deps(files: dict[str, str]) -> list[str]:
    found = set()
    for name, text in files.items():
        low = text.lower()
        for lib in AI_LIBS:
            if lib == "ai":  # the Vercel AI SDK; only trust it as a package.json key
                if name == "package.json" and re.search(r'"ai"\s*:', low):
                    found.add("ai (vercel)")
                continue
            if re.search(rf"(^|[\s\"'\[,=<>~^]){re.escape(lib)}([\s\"'\]=<>~^,\[]|$)", low, re.MULTILINE):
                found.add(lib)
    return sorted(found)


def patch_excerpt(files: list[dict]) -> str:
    """Keep ~3k chars of diff, preferring files whose path/patch mentions decision keywords."""
    def relevance(f: dict) -> int:
        return len(DECISION_KEYWORDS.findall(f.get("filename", ""))) * 3 + \
            len(DECISION_KEYWORDS.findall(f.get("patch", "") or ""))
    out, used = [], 0
    for f in sorted(files, key=relevance, reverse=True):
        patch = f.get("patch") or ""
        if not patch:
            continue
        chunk = f"--- {f['filename']}\n{patch}"
        room = PATCH_BUDGET - used
        if room <= 200:
            break
        out.append(chunk[:room])
        used += min(len(chunk), room)
    return "\n".join(out)


def keyword_hits(*texts: str) -> list[str]:
    hits = set()
    for t in texts:
        hits.update(m.lower() for m in DECISION_KEYWORDS.findall(t or ""))
    return sorted(hits)


def collect_repo(repo: str, settings: Settings,
                 progress: Callable[[str], None] = lambda _m: None) -> RepoSnapshot:
    """Collect everything for one repo (read-only): metadata, then PRs and people."""
    gh = GitHubClient(settings)
    snap = collect_repo_meta(repo, gh, progress)
    return collect_prs(snap, gh, settings, progress)


def collect_repo_meta(repo: str, gh: GitHubClient,
                      progress: Callable[[str], None] = lambda _m: None) -> RepoSnapshot:
    """Stage 1: repo-level data only (no people). Enough for the Drex repo-fit check."""
    o_r = parse_repo(repo)

    progress("Fetching repo metadata")
    meta = gh.get(f"/repos/{o_r}")
    if meta is None:
        raise ValueError(f"Repo {o_r} not found or not public.")
    o_r = meta.get("full_name", o_r)

    readme = _decode_content(gh.get(f"/repos/{o_r}/readme"))[:README_BUDGET]
    dep_texts = {}
    for name in DEP_FILES:
        txt = _decode_content(gh.get(f"/repos/{o_r}/contents/{name}"))
        if txt:
            dep_texts[name] = txt
    ai_deps = detect_ai_deps(dep_texts)

    contributors_raw = gh.get(f"/repos/{o_r}/contributors", {"per_page": 100}) or []
    contributors = [c["login"] for c in contributors_raw if c.get("login") and not is_bot(c["login"], c.get("type", ""))]
    return RepoSnapshot(repo=o_r, meta={k: meta.get(k) for k in
                                        ("full_name", "description", "topics", "language", "stargazers_count",
                                         "html_url", "forks_count", "open_issues_count")},
                        readme=readme, ai_deps=ai_deps, contributors=contributors, prs=[],
                        github_requests=gh.requests_made)


def collect_prs(snap: RepoSnapshot, gh: GitHubClient, settings: Settings,
                progress: Callable[[str], None] = lambda _m: None) -> RepoSnapshot:
    """Stage 2 (only for repos that passed repo fit): open PRs, changed files, public profiles."""
    o_r = snap.repo
    progress("Listing open PRs")
    pulls: list[dict] = []
    page = 1
    while len(pulls) < settings.max_prs * 2 and page <= 5:
        batch = gh.get(f"/repos/{o_r}/pulls", {"state": "open", "per_page": 100, "page": page,
                                              "sort": "created", "direction": "desc"}) or []
        pulls.extend(batch)
        if len(batch) < 100:
            break
        page += 1

    human, bots = [], 0
    for p in pulls:
        user = p.get("user") or {}
        if is_bot(user.get("login", ""), user.get("type", "")):
            bots += 1
            continue
        human.append(p)
    human = human[: settings.max_prs]

    progress(f"Fetching changed files for {len(human)} PRs")

    def build_pr(p: dict) -> PullRequest:
        files = gh.get(f"/repos/{o_r}/pulls/{p['number']}/files", {"per_page": 100}) or []
        body = (p.get("body") or "")[:4000]
        paths = [f["filename"] for f in files]
        excerpt = patch_excerpt(files)
        return PullRequest(
            number=p["number"], title=p.get("title", ""), url=p.get("html_url", ""),
            author_login=p["user"]["login"], author_association=p.get("author_association", ""),
            body=body, labels=[l["name"] for l in p.get("labels", [])], files=paths,
            patch_excerpt=excerpt, keyword_hits=keyword_hits(p.get("title", ""), body, " ".join(paths), excerpt),
            created_at=p.get("created_at", ""),
        )

    with ThreadPoolExecutor(max_workers=8) as ex:
        prs = list(ex.map(build_pr, human))

    progress("Fetching public profiles of PR authors")
    logins = sorted({pr.author_login for pr in prs})

    def fetch_person(login: str) -> Person | None:
        u = gh.get(f"/users/{login}")
        if not u or is_bot(login, u.get("type", "")):
            return None
        # Public profile fields only. We never read emails from commits.
        return Person(login=login, name=u.get("name") or "", company=u.get("company") or "",
                      blog=u.get("blog") or "", twitter=u.get("twitter_username") or "",
                      public_email=u.get("email") or "", location=u.get("location") or "",
                      bio=u.get("bio") or "")

    with ThreadPoolExecutor(max_workers=8) as ex:
        people = {p.login: p for p in ex.map(fetch_person, logins) if p}

    snap.prs, snap.people, snap.skipped_bots = prs, people, bots
    snap.github_requests = gh.requests_made
    return snap


class GitHubSource(Source):
    name = "github"

    def __init__(self, settings: Settings):
        self.settings = settings

    def collect(self, target: str) -> list[Signal]:
        return [pr.to_signal() for pr in collect_repo(target, self.settings).prs]
