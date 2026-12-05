import pytest

from reporeach.core.models import Person, PullRequest
from reporeach.scoring.drex_client import DrexResult
from reporeach.scoring.leads import lead_score, rank_leads
from reporeach.scoring.pr_fit import PRFit


def fit(login, number, drex_fit, strength, qualified=True, assoc="CONTRIBUTOR", seniority=0.5, use_case="llm_routing"):
    pr = PullRequest(number=number, title=f"PR {number}", url="", author_login=login, author_association=assoc,
                     body="", labels=[], files=[], patch_excerpt="", keyword_hits=[])
    res = DrexResult(answers={}, input_tokens=0, latency_ms=0, cost_usd=0, source="simulated", model="t")
    return PRFit(pr=pr, drex_fit=drex_fit, use_case=use_case, use_case_probs={}, fit_strength=strength,
                 seniority=seniority, qualified=qualified, result=res)


def test_score_formula_matches_docstring():
    fits = [fit("a", 1, 0.9, 3.0), fit("a", 2, 0.6, 2.0)]
    # max(0.9*3/3, 0.6*2/3) + 0.15*2 + 0.10*1 + 0.05*1
    assert lead_score(fits, maintainer=True, has_contact=True) == pytest.approx(0.9 + 0.3 + 0.1 + 0.05)


def test_repeated_prs_capped_at_three():
    fits = [fit("a", i, 1.0, 3.0) for i in range(6)]
    assert lead_score(fits, False, False) == pytest.approx(1.0 + 0.45)


def test_ranking_drops_unqualified_excluded_and_caps():
    fits = [fit("strong", 1, 0.95, 3.0), fit("weak", 2, 0.65, 2.0), fit("nofit", 3, 0.2, 0.5, qualified=False),
            fit("blocked", 4, 0.99, 3.0), fit("maint", 5, 0.7, 2.1, assoc="MEMBER")]
    people = {"strong": Person("strong", public_email="s@example.com")}
    leads = rank_leads(fits, people, contributors=[], max_leads=2, excluded={"blocked"})
    assert [l.login for l in leads] == ["strong", "maint"]
    assert leads[0].contact_status == "public_email"
    assert leads[1].is_maintainer and leads[1].contact_status == "no_public_email"


def test_best_pr_is_strongest_evidence():
    leads = rank_leads([fit("a", 1, 0.7, 2.0), fit("a", 2, 0.9, 3.0)], {}, [], 5)
    assert leads[0].best.pr.number == 2 and len(leads[0].qualifying) == 2
