"""Keka careers pages (many Indian companies): the job list, and the apply form the extension fills. Every form ends
with a picture CAPTCHA, so the app never submits these."""

from __future__ import annotations

import re

from app.apply import submit as autosubmit
from app.apply.platforms import APP_SOURCES, TAB_SOURCES
from app.companies import CompanyBoard
from app.sources import get_source
from tests.test_assist import browser  # noqa: F401
from tests.test_sources import client_for
from tests.test_tab_forms import _fill


def test_keka_jobs():
    c = client_for({"GET /careers/api/jobs/default/active": [
        {"id": 42, "title": " AI Intern ", "description": "<p>Build agents</p>", "experience": "0- 1 year",
         "publishedOn": "2026-12-01T00:00:00Z", "jobLocations": [{"city": "Pune", "state": "MH", "countryName": "India"}]},
        {"id": 43, "title": "Trainee", "description": "", "experience": "Freshers", "jobLocations": []},
        {"id": 44, "title": "Engineer", "description": "", "experience": "3+ years", "jobLocations": None}]})
    a, b, d = get_source("keka").list_jobs(CompanyBoard("Acme", "keka", "acme"), c)
    assert (a.external_id, a.title, a.location) == ("acme:42", "AI Intern", "Pune, MH, India")
    assert a.apply_url == "https://acme.keka.com/careers/applyjob/42"
    assert a.description.startswith("Experience required: 0-1 years") and "Build agents" in a.description
    assert b.location == "India" and b.description == "Experience: Freshers"
    assert d.description == "Experience required: 3+ years"


def test_keka_is_filled_in_your_chrome_and_never_submitted():
    assert "keka" in TAB_SOURCES and "keka" not in APP_SOURCES
    assert autosubmit.why_not("keka", [dict(label="Name", required=True, value="x", source="profile")], "/r.pdf")


def test_keka_form(client, browser):  # noqa: F811
    page, fields, _ = _fill(client, browser, "keka.html", "Acme - ML Intern", "https://acme.keka.com/careers/applyjob/42")
    val = lambda i: page.evaluate("(i) => document.getElementById(i).value", i)  # noqa: E731
    assert not any(re.search("captcha", f["label"], re.I) for f in fields)
    assert not any(f.get("current") in ("Years", "Months", "INR") for f in fields)    # fixed words, not questions
    assert page.evaluate("document.getElementsByName('mobilePhone.countryCode')[0].value") == "+91"
    assert re.fullmatch(r"\d\d-\d\d-\d{4}", val("dateOfBirth"))
    assert val("workExperience.years") == "0" and val("availability") == "0"
    assert re.fullmatch(r"\d{6,7}", val("expectedSalary.amount"))
    assert val("locationPreference") == "Surat"                                      # the only city it's offered in
    assert val("companyName_0") == "Example Org"
    assert val("experienceDateOfJoining_0") == "May 2025"
    assert "Bachelor" in val("degree_0") and re.fullmatch(r"[A-Z][a-z]+ \d{4}", val("dateOfCompletion_0"))
    assert page.locator("[id^='skill-']").count() > 2 and val("skills") == ""
    assert not page.is_checked("#candidateConsent")                                  # yours to tick
    assert "245, 158, 11" in page.evaluate("candidateConsent.style.outline")
    assert val("captcha") == "" and page.is_disabled("#jobApplicationSubmitButton")
    page.close()
