"""Plain dataclasses shared by collectors and scoring. No ORM on purpose."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Signal:
    """One piece of public evidence that someone works on a decision-shaped problem.

    GitHub PRs, Reddit posts and Discord messages all become Signals, so the
    Drex fit -> lead -> draft -> review flow is the same for every source.
    """
    source: str            # github_pr | reddit | discord
    author: str            # login / username
    text: str              # title + body
    url: str
    created_at: str = ""
    context: dict[str, Any] = field(default_factory=dict)


@dataclass
class PullRequest:
    number: int
    title: str
    url: str
    author_login: str
    author_association: str
    body: str
    labels: list[str]
    files: list[str]
    patch_excerpt: str
    keyword_hits: list[str]
    created_at: str = ""

    def to_signal(self) -> Signal:
        return Signal(
            source="github_pr",
            author=self.author_login,
            text=f"{self.title}\n\n{self.body}",
            url=self.url,
            created_at=self.created_at,
            context={"number": self.number, "files": self.files},
        )


@dataclass
class Person:
    login: str
    name: str = ""
    company: str = ""
    blog: str = ""
    twitter: str = ""
    public_email: str = ""
    location: str = ""
    bio: str = ""
