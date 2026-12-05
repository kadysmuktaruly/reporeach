"""M0 smoke test: send the documented example to Drex and print answers + latency,
then fetch one repo from GitHub. Run: .venv/bin/python scripts/drex_smoke.py"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx  # noqa: E402

from reporeach.core.config import get_settings  # noqa: E402

s = get_settings()
body = {
    "model": s.drex_model,
    "state": "Help! My payouts have been failing for 3 days.",
    "questions": {
        "is_urgent": {"type": "noul", "instructions": "Does this convey urgency?"},
        "department": {"type": "choice", "instructions": "Which team should handle this?",
                       "criteria": {"billing": "Payments", "technical": "Bugs", "sales": "Pricing"}},
        "frustration": {"type": "score", "instructions": "How frustrated is the customer?",
                        "criteria": ["Calm", "Frustrated", "Very angry"]},
    },
}
url = s.drex_base_url.rstrip("/") + s.drex_endpoint_path
print(f"Drex: POST {url} model={s.drex_model}")
if not s.drex_api_key:
    print("  DREX_API_KEY is not set: skipping the Drex call.")
else:
    t0 = time.perf_counter()
    r = httpx.post(url, json=body, timeout=60, headers={"Authorization": f"Bearer {s.drex_api_key}"})
    ms = (time.perf_counter() - t0) * 1000
    print(f"  HTTP {r.status_code} in {ms:.0f} ms")
    print("  " + r.text[:1500])

headers = {"Authorization": f"Bearer {s.github_token}"} if s.github_token else {}
r = httpx.get("https://api.github.com/repos/BerriAI/litellm", headers=headers, timeout=30)
print(f"GitHub: HTTP {r.status_code}, rate limit remaining {r.headers.get('X-RateLimit-Remaining')}, "
      f"stars {r.json().get('stargazers_count')}")
