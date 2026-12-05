"""Guarantee: no code path can send email or write to GitHub. Enforced by scanning the source."""
import ast
import re
from pathlib import Path

PKG = Path(__file__).resolve().parents[1] / "reporeach"
SOURCES = [p for p in PKG.rglob("*.py")]

FORBIDDEN_MODULES = {"smtplib", "sendgrid", "mailgun", "yagmail", "email.mime", "boto3", "github", "PyGithub", "praw"}
WRITE_METHODS = {"post", "patch", "put", "delete"}


def _imports(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield node.module


def test_sources_found():
    assert len(SOURCES) > 15


def test_no_email_or_github_sdk_imports():
    for path in SOURCES:
        mods = set(_imports(ast.parse(path.read_text("utf-8"))))
        bad = {m for m in mods if any(m == f or m.startswith(f + ".") for f in FORBIDDEN_MODULES)}
        assert not bad, f"{path.name} imports {bad}"


def test_no_write_http_calls_to_github():
    """Any .post/.patch/.put/.delete call must not be in a file that talks to api.github.com,
    and must not target a GitHub URL."""
    for path in SOURCES:
        text = path.read_text("utf-8")
        tree = ast.parse(text)
        writes = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                  and n.func.attr in WRITE_METHODS]
        if "api.github.com" in text:
            assert not writes, f"{path.name} talks to GitHub and has a write call"
        for call in writes:
            seg = ast.get_source_segment(text, call) or ""
            assert "github.com" not in seg, f"{path.name}: write call to GitHub: {seg[:80]}"


def test_github_client_is_get_only():
    from reporeach.collectors.github import GitHubClient
    public = {m for m in dir(GitHubClient) if not m.startswith("_")}
    assert public == {"get"}, public


def test_only_dry_run_outbox():
    from reporeach.outreach import outbox
    assert outbox.DRY_RUN is True
    tree = ast.parse((PKG / "outreach" / "outbox.py").read_text())
    called = {(n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", ""))
              for n in ast.walk(tree) if isinstance(n, ast.Call)}
    assert not {c for c in called if re.search(r"sendmail|send_message|smtp", c, re.IGNORECASE)}
