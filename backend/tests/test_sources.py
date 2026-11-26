from __future__ import annotations

import json

import httpx
import pytest

import app.sources.workday as wd_mod
from app.companies import CompanyBoard, load_companies
from app.sources import get_source, html_to_text


def client_for(routes: dict[str, object]) -> httpx.Client:
    """Mock HTTP: route key is 'METHOD path' (query ignored); value is JSON or (status, JSON)."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        key = f"{request.method} {request.url.path}"
        calls.append(key)
        if key not in routes:
            return httpx.Response(404, json={"error": "not found"})
        val = routes[key]
        if callable(val):
            val = val(request)
        status, body = val if isinstance(val, tuple) else (200, val)
        return httpx.Response(status, json=body)

    c = httpx.Client(transport=httpx.MockTransport(handler))
    c.calls = calls  # type: ignore[attr-defined]
    return c


def test_html_to_text_handles_escaped_html():
    raw = "&lt;p&gt;Hello &amp;amp; welcome&lt;/p&gt;&lt;ul&gt;&lt;li&gt;Python&lt;/li&gt;&lt;/ul&gt;"
    assert html_to_text(raw) == "Hello & welcome\n\n• Python"


def test_greenhouse():
    c = client_for({"GET /v1/boards/acme/jobs": {"jobs": [{
        "id": 7, "title": " ML Intern ", "absolute_url": "https://boards.greenhouse.io/acme/jobs/7",
        "location": {"name": "Hyderabad"}, "offices": [{"name": "India"}],
        "content": "&lt;p&gt;Build models&lt;/p&gt;", "first_published": "2026-11-01T10:00:00Z"}]}})
    jobs = get_source("greenhouse").list_jobs(CompanyBoard("Acme", "greenhouse", "acme"), c)
    j = jobs[0]
    assert (j.external_id, j.title, j.location, j.description) == ("acme:7", "ML Intern", "Hyderabad | India",
                                                                   "Build models")
    assert j.posted_at.year == 2026


def test_lever():
    c = client_for({"GET /v0/postings/acme": [{
        "id": "abc", "text": "Software Engineer Intern", "hostedUrl": "https://jobs.lever.co/acme/abc",
        "applyUrl": "https://jobs.lever.co/acme/abc/apply", "workplaceType": "hybrid",
        "categories": {"location": "Pune", "allLocations": ["Pune", "Remote"], "commitment": "Intern"},
        "descriptionPlain": "Join us.", "lists": [{"text": "Requirements", "content": "<li>Java</li>"}],
        "salaryRange": {"min": 20000, "max": 30000, "currency": "INR", "interval": "per-month"},
        "createdAt": 1762000000000}]})
    j = get_source("lever").list_jobs(CompanyBoard("Acme", "lever", "acme"), c)[0]
    assert j.location == "Pune | Remote" and j.remote and j.employment_type == "Intern"
    assert "Requirements" in j.description and "Java" in j.description
    assert j.compensation == "INR 20,000–30,000 per month"


def test_ashby():
    c = client_for({"GET /posting-api/job-board/acme": {"jobs": [
        {"id": "1", "title": "AI Engineer", "location": "Bengaluru", "secondaryLocations": [{"location": "Remote"}],
         "isRemote": False, "employmentType": "FullTime", "descriptionPlain": "LLMs", "jobUrl": "https://a/1",
         "applyUrl": "https://a/1/apply", "publishedAt": "2026-11-10T00:00:00.000Z",
         "address": {"postalAddress": {"addressCountry": "India"}},
         "compensation": {"compensationTierSummary": "₹12L – ₹18L"}},
        {"id": "2", "title": "Hidden", "isListed": False}]}})
    jobs = get_source("ashby").list_jobs(CompanyBoard("Acme", "ashby", "acme"), c)
    assert len(jobs) == 1
    assert jobs[0].location == "Bengaluru | Remote (India)" and jobs[0].compensation == "₹12L – ₹18L"


def test_smartrecruiters_list_then_detail():
    c = client_for({
        "GET /v1/companies/Acme/postings": {"totalFound": 1, "content": [{
            "id": "99", "name": "Graduate Engineer Trainee", "location": {"city": "Hyderabad", "remote": False},
            "releasedDate": "2026-11-05T00:00:00Z", "typeOfEmployment": {"label": "Full-time"},
            "experienceLevel": {"label": "Entry Level"}}]},
        "GET /v1/companies/Acme/postings/99": {"postingUrl": "https://jobs.smartrecruiters.com/Acme/99",
                                               "applyUrl": "https://jobs.smartrecruiters.com/Acme/99/apply",
                                               "jobAd": {"sections": {"jobDescription": {"title": "About",
                                                                                         "text": "<p>Code</p>"}}}},
    })
    src = get_source("smartrecruiters")
    board = CompanyBoard("Acme", "smartrecruiters", "Acme")
    j = src.list_jobs(board, c)[0]
    assert j.description is None and j.location == "Hyderabad, India"
    j = src.fill_detail(j, board, c)
    assert "Experience level: Entry Level" in j.description and "Code" in j.description
    assert j.apply_url.endswith("/apply")


def test_workday_uses_india_facet_and_fetches_detail(monkeypatch):
    monkeypatch.setattr(wd_mod, "PAUSE", 0)
    bodies = []

    def jobs(req: httpx.Request):
        body = json.loads(req.content)
        bodies.append(body)
        if not body["appliedFacets"] and body["offset"] == 0 and len(bodies) == 1:
            return {"total": 500, "facets": [{"facetParameter": "Location_Country", "values": [
                {"descriptor": "United States", "id": "us1"}, {"descriptor": "India", "id": "in1"}]}],
                "jobPostings": []}
        return {"total": 1, "jobPostings": [{"title": "Software Intern", "locationsText": "2 Locations",
                                             "externalPath": "/job/Bengaluru/Software-Intern_JR123"}]}

    c = client_for({
        "POST /wday/cxs/acme/Ext/jobs": jobs,
        "GET /wday/cxs/acme/Ext/job/Bengaluru/Software-Intern_JR123": {"jobPostingInfo": {
            "location": "Bengaluru", "additionalLocations": ["Hyderabad"], "country": {"descriptor": "India"},
            "jobDescription": "<p>Build things</p>", "timeType": "Full time",
            "externalUrl": "https://acme.wd1.myworkdayjobs.com/Ext/job/x"}},
    })
    board = CompanyBoard("Acme", "workday", host="acme.wd1.myworkdayjobs.com", site="Ext")
    src = get_source("workday")
    j = src.list_jobs(board, c)[0]
    assert bodies[1]["appliedFacets"] == {"Location_Country": ["in1"]}
    assert j.external_id == "acme:JR123"
    j = src.fill_detail(j, board, c)
    assert j.location == "Bengaluru | Hyderabad (India)" and j.description == "Build things"


def test_load_companies(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("boards:\n  greenhouse:\n    - {name: Acme, token: acme}\n    - beta\n"
                 "  workday:\n    - {name: W, host: w.wd1.myworkdayjobs.com, site: S, enabled: false}\n")
    boards = load_companies(p)
    assert [(b.name, b.ats, b.enabled) for b in boards] == [("Acme", "greenhouse", True), ("Beta", "greenhouse", True),
                                                            ("W", "workday", False)]
    assert load_companies(tmp_path / "missing.yaml") == []


def test_unknown_source():
    with pytest.raises(ValueError):
        get_source("taleo")
