from __future__ import annotations

import json

from sqlalchemy import select

from app.discovery import _Ctx, scan_jobboard
from app.db import init_db, make_engine, make_session_factory
from app.models import DiscoveryRun, Job, JobStatus
from app.profile import load_profile
from app.sources.jobboards import Budget, Internshala, LinkedIn, SearchPlan, Unstop, Wellfound
from tests.conftest import FIXTURE_PROFILE
from tests.test_sources import client_for

LI_CARDS = """
<li><div class="base-card" data-entity-urn="urn:li:jobPosting:4011">
  <a class="base-card__full-link absolute" href="https://in.linkedin.com/jobs/view/ml-intern-at-acme-4011?position=1&amp;refId=x"></a>
  <h3 class="base-search-card__title">  Machine Learning Intern </h3>
  <h4 class="base-search-card__subtitle"><a href="#">Acme AI</a></h4>
  <span class="job-search-card__location">Hyderabad, Telangana, India</span>
  <time class="job-search-card__listdate" datetime="2026-11-20">6 days ago</time></div></li>
<li><div class="base-card" data-entity-urn="urn:li:jobPosting:4012">
  <a class="base-card__full-link" href="https://in.linkedin.com/jobs/view/swe-at-big-4012?x=1"></a>
  <h3 class="base-search-card__title">Software Engineer</h3>
  <h4 class="base-search-card__subtitle"><a>BigCo</a></h4>
  <span class="job-search-card__location">Bengaluru, Karnataka, India</span></div></li>
"""

LI_DETAIL = """<div class="show-more-less-html__markup">We need <b>Python</b> and PyTorch.</div>
<h3 class="description__job-criteria-subheader">Seniority level</h3><span class="description__job-criteria-text">{level}</span>
<h3 class="description__job-criteria-subheader">Employment type</h3><span class="description__job-criteria-text">{emp}</span>
<span class="apply-button__offsite-apply-icon-svg"></span>"""

IS_LIST = """
<div class="container-fluid individual_internship" id="individual_internship_5551" data-href='/internship/detail/ml-internship-at-emoolar5551'>
  <h2 class="job-internship-name"><a class="job-title-href" href="/internship/detail/ml-internship-at-emoolar5551">Machine Learning</a></h2>
  <p class="company-name">Emoolar Technology</p>
  <div class="row-1-item locations"><span><a>Work from home</a></span></div>
  <div class="row-1-item"><i class="ic-16-money"></i><span class="stipend">₹ 6,500 - 8,000 /month</span></div>
</div>
<div class="container-fluid individual_internship" id="individual_internship_5552" data-href='/internship/detail/web-dev-at-zen5552'>
  <a class="job-title-href" href="/internship/detail/web-dev-at-zen5552">Web Development</a>
  <p class="company-name">Zen Labs</p>
  <div class="row-1-item locations"><a>Hyderabad</a></div>
  <div class="row-1-item"><i class="ic-16-money"></i><span>₹ 20,000 /month</span></div>
  Job offer upto <span>₹ 4LPA</span> post internship
</div>"""
IS_DETAIL = """<div class="internship_details">About the work from home internship. Build ML models in Python.</div>
<div class="activity_section"></div>"""

WF_PAGE = "<script id=\"__NEXT_DATA__\" type=\"application/json\">" + json.dumps({"props": {"pageProps": {"apolloState": {"data": {
    "StartupResult:1": {"__typename": "StartupResult", "name": "Simplismart",
                        "highlightedJobListings": [{"__ref": "JobListingSearchResult:77"}]},
    "JobListingSearchResult:77": {"__typename": "JobListingSearchResult", "id": "77", "slug": "ml-engineer",
                                  "title": "ML Engineer", "jobType": "full-time", "locationNames": ["Bengaluru"],
                                  "remote": False, "compensation": "₹20L – ₹30L", "yearsExperienceMin": 3,
                                  "description": "Build GPU inference.", "liveStartAt": 1789403438},
}}}}}) + "</script>"


def plan():
    return SearchPlan(keywords={"ai_ml_engineer": ["machine learning"], "software_engineer": ["software engineer"]},
                      internshala_categories={"ai_ml_engineer": ["machine-learning"]},
                      families=["ai_ml_engineer", "software_engineer"], max_requests=20)


def test_linkedin_cards_and_detail():
    jobs = LinkedIn.parse_cards(LI_CARDS)
    assert [(j.external_id, j.title, j.company) for j in jobs] == [("4011", "Machine Learning Intern", "Acme AI"),
                                                                    ("4012", "Software Engineer", "BigCo")]
    assert jobs[0].url == "https://in.linkedin.com/jobs/view/ml-intern-at-acme-4011"  # tracking query removed
    assert jobs[0].posted_at.year == 2026
    c = client_for({"GET /jobs-guest/jobs/api/jobPosting/4011": None})
    c._transport = __import__("httpx").MockTransport(
        lambda r: __import__("httpx").Response(200, text=LI_DETAIL.format(level="Internship", emp="Internship")))
    j = LinkedIn().fill_detail(jobs[0], c, Budget(left=5, pause=0))
    assert "Python" in j.description and "Seniority level: Internship" in j.description
    assert j.employment_type == "Intern" and j.extra["apply"] == "company site"


def test_internshala_cards():
    jobs = Internshala.parse_cards(IS_LIST, "internship")
    a, b = jobs
    assert (a.external_id, a.title, a.company, a.remote) == ("5551", "Machine Learning Intern", "Emoolar Technology", True)
    assert a.compensation == "₹ 6,500 - 8,000 /month" and a.url.endswith("/ml-internship-at-emoolar5551")
    assert b.location == "Hyderabad" and "job offer up to ₹ 4LPA" in b.compensation


def test_unstop_and_wellfound_parsing():
    j = Unstop.parse_item({"id": 9, "title": "ML Engineer Internship ", "subtype": "internships", "region": "online",
                           "organisation": {"name": "Vortizo AI"}, "seo_url": "https://unstop.com/internships/x-9",
                           "details": "<p>Use PyTorch</p>", "locations": []})
    assert (j.company, j.location, j.remote, j.employment_type, j.description) == ("Vortizo AI", "Remote", True, "Intern",
                                                                                    "Use PyTorch")
    w = Wellfound.parse_page(WF_PAGE)[0]
    assert (w.company, w.title, w.url) == ("Simplismart", "ML Engineer", "https://wellfound.com/jobs/77-ml-engineer")
    assert w.description.startswith("Experience required: 3+ years")


def _ctx(settings):
    engine = make_engine(settings.database_url)
    init_db(engine)
    s = make_session_factory(engine)()
    run = DiscoveryRun(trigger="test", status="running", errors=[])
    s.add(run)
    s.commit()
    return s, _Ctx(s, run, load_profile(FIXTURE_PROFILE))


def test_scan_internshala_filters_and_stores(settings):
    import httpx

    def handler(req):
        p = req.url.path
        if p == "/internships/machine-learning-internship/":
            return httpx.Response(200, text=IS_LIST)
        if p.startswith("/internship/detail/"):
            return httpx.Response(200, text=IS_DETAIL)
        return httpx.Response(404, text="")

    s, ctx = _ctx(settings)
    scan_jobboard(ctx, "internshala", plan(), httpx.Client(transport=httpx.MockTransport(handler)))
    jobs = {j.external_id: j for j in s.scalars(select(Job))}
    assert jobs["5551"].status == JobStatus.SKIPPED and "below your" in jobs["5551"].skip_reason  # ₹8k < ₹15k
    assert jobs["5552"].status == JobStatus.NEW and "Build ML models" in jobs["5552"].description


def test_blocked_board_stops_quietly(settings):
    import httpx

    s, ctx = _ctx(settings)
    calls = []

    def handler(req):
        calls.append(req.url.path)
        if "seeMoreJobPostings" in req.url.path:
            return httpx.Response(200, text=LI_CARDS)
        return httpx.Response(429, text="slow down")

    scan_jobboard(ctx, "linkedin", plan(), httpx.Client(transport=httpx.MockTransport(handler)))
    assert any("stopped early" in e for e in ctx.run.errors)
    assert len([c for c in calls if "jobPosting" in c]) == 1  # stopped at the first refusal


def test_senior_linkedin_jobs_are_skipped(settings):
    import httpx

    s, ctx = _ctx(settings)

    def handler(req):
        if "seeMoreJobPostings" in req.url.path:
            return httpx.Response(200, text=LI_CARDS)
        return httpx.Response(200, text=LI_DETAIL.format(level="Mid-Senior level", emp="Full-time"))

    scan_jobboard(ctx, "linkedin", plan(), httpx.Client(transport=httpx.MockTransport(handler)))
    assert {j.skip_reason for j in s.scalars(select(Job))} == {"Senior / experienced role"}


def test_budget_caps_requests():
    import pytest

    from app.sources.jobboards import BoardBlocked

    b = Budget(left=2, pause=0)
    b.take()
    b.take()
    with pytest.raises(BoardBlocked):
        b.take()


def test_search_terms_put_focus_first():
    p = SearchPlan(keywords={"ai_ml_engineer": ["machine learning", "deep learning", "llm"], "software_engineer":
                             ["software engineer", "java developer"]},
                   internshala_categories={"software_engineer": ["software-development"], "ai_ml_engineer": ["machine-learning"]},
                   families=["software_engineer", "ai_ml_engineer"], focus_families=["ai_ml_engineer"],
                   focus_locations=["Hyderabad"])
    assert p.terms() == ["machine learning", "deep learning", "llm", "software engineer"]
    assert p.focus_terms() == ["machine learning"]
    assert p.categories() == (["machine-learning"], ["software-development"])
