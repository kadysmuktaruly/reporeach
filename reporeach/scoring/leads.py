"""Turn qualifying PRs into ranked leads (people). Most people are dropped on purpose.

Lead score (plan §7.4), all terms in [0, 1]-ish so it is easy to explain:
    score = max over PRs of (drex_fit * fit_strength / 3)       # best evidence
          + 0.15 * min(#qualifying PRs, 3)                      # repeated work on the topic
          + 0.10 * is_maintainer                                # can adopt it for the project
          + 0.05 * has_public_contact                           # we can actually reach them
"""
from __future__ import annotations

from dataclasses import dataclass, field

from reporeach.core.models import Person
from reporeach.scoring.pr_fit import PRFit

MAINTAINER_ASSOCIATIONS = {"OWNER", "MEMBER", "COLLABORATOR"}


@dataclass
class Lead:
    login: str
    score: float
    best: PRFit
    qualifying: list[PRFit] = field(default_factory=list)
    is_maintainer: bool = False
    contact_status: str = "no_public_email"


def is_maintainer(fits: list[PRFit], top_contributors: set[str]) -> bool:
    login = fits[0].pr.author_login
    return (any(f.pr.author_association in MAINTAINER_ASSOCIATIONS for f in fits)
            or login in top_contributors
            or max(f.seniority for f in fits) >= 1.5)


def lead_score(fits: list[PRFit], maintainer: bool, has_contact: bool) -> float:
    best = max(f.drex_fit * f.fit_strength / 3 for f in fits)
    return round(best + 0.15 * min(len(fits), 3) + 0.10 * maintainer + 0.05 * has_contact, 4)


def rank_leads(fits: list[PRFit], people: dict[str, Person], contributors: list[str], max_leads: int,
               excluded: set[str] = frozenset()) -> list[Lead]:
    """Group qualifying PRs by author, score, and keep the top `max_leads`.

    `excluded` holds logins that must not become leads (do-not-contact, or already a lead
    from an earlier run: one lead per person across all runs).
    """
    by_author: dict[str, list[PRFit]] = {}
    for f in fits:
        if f.qualified and f.pr.author_login not in excluded:
            by_author.setdefault(f.pr.author_login, []).append(f)

    top = set(contributors[:10])
    leads = []
    for login, group in by_author.items():
        person = people.get(login)
        has_email = bool(person and person.public_email)
        maint = is_maintainer(group, top)
        best = max(group, key=lambda f: f.drex_fit * f.fit_strength)
        leads.append(Lead(login=login, score=lead_score(group, maint, has_email), best=best,
                          qualifying=sorted(group, key=lambda f: -f.drex_fit * f.fit_strength),
                          is_maintainer=maint, contact_status="public_email" if has_email else "no_public_email"))
    leads.sort(key=lambda l: -l.score)
    return leads[:max_leads]
