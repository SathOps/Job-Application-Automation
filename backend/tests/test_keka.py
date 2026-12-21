"""Keka careers pages (many Indian companies): the job list, and the apply form the extension fills. Every form ends
with a picture CAPTCHA, so the app never submits these."""

from __future__ import annotations

import base64
import re

import pytest

from app.apply import submit as autosubmit
from app.apply.answers import invented_tools, unreadable
from app.apply.platforms import APP_SOURCES, TAB_SOURCES
from app.companies import CompanyBoard
from app.sources import get_source
from tests.test_assist import browser  # noqa: F401
from tests.test_sources import client_for
from tests.test_assist import EXT
from tests.test_tab_forms import FIX, _fill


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


def test_keka_screening_questions_are_read_not_guessed(client, browser, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.apply.answers.AnswerEngine._knows", lambda self, text: text == "Python")
    page, fields, res = _fill(client, browser, "keka.html", "Acme - ML Intern", "https://acme.keka.com/careers/applyjob/42")
    by = {f["label"]: f for f in fields}
    mumbai = by["This role is for Mumbai-based candidates only. Please confirm eligibility. *"]
    tools = by["Which of the following have you worked hands-on with? *"]
    assert (mumbai["kind"], mumbai["options"], mumbai["required"]) == ("radio", ["Eligible", "Not Eligible"], True)
    assert (tools["kind"], tools["options"], tools["required"]) == ("checkbox_group", ["Python", "COBOL"], True)  # one question
    assert page.is_checked("#lapYes")
    assert page.is_checked("#tPython") and not page.is_checked("#tCobol")      # only what your profile has
    left = {u["label"] for u in res["unresolved"]}
    assert any("Mumbai-based" in x for x in left)                              # only you can say
    assert not page.is_checked("#lostYes") and not page.is_checked("#lostNo")  # no question found: never a guess
    asked = " ".join(q["text"] for q in client.get("/api/questions").json())
    assert "screeningQuestions" not in asked
    got = page.evaluate("(k) => window.__jobAppFill.readValues(k)", [{"key": tools["key"], "label": "t"}])
    assert got[0]["value"] == "Python"
    page.close()


def test_keka_resume_reader_guesses_are_cleared(client, browser):  # noqa: F811
    page = browser.new_page()
    page.goto((FIX / "keka.html").as_uri())
    page.evaluate((EXT / "page.js").read_text())
    go = "(p) => window.__jobAppFill.prepare(p)"
    cv = {"name": "r.pdf", "b64": base64.b64encode(b"%PDF-1.4").decode()}
    assert page.evaluate(go, {"resume": cv, "counts": {"work experience": 2, "education": 1}}) is True
    assert page.input_value("#firstName") == "" and page.input_value("#locationPreference") == ""
    assert page.locator("[id^='skill-']").count() == 0
    names = page.eval_on_selector_all("[name$='.companyName']", "e => e.map((x) => [x.name, x.value]).sort()")
    assert names == [["ExperienceDetails[0].companyName", ""], ["ExperienceDetails[1].companyName", ""]]
    page.fill("#firstName", "Typed")
    assert page.evaluate(go, {"resume": cv, "counts": {"work experience": 2}}) is False   # already uploaded: nothing touched
    assert page.input_value("#firstName") == "Typed"
    page.close()


def test_keka_adds_a_row_for_each_job(browser):  # noqa: F811
    page = browser.new_page()
    page.goto((FIX / "keka.html").as_uri())
    page.evaluate((EXT / "page.js").read_text())
    page.evaluate("(p) => window.__jobAppFill.prepare(p)", {"resume": {"name": "r.pdf", "b64": "JVBERg=="}, "counts": {"work experience": 6}})
    assert page.locator("[name$='.companyName']").count() == 6
    page.close()


@pytest.mark.parametrize("label", ["screeningQuestions.93ff8a10-1111-4222-8333-444455556666.answer", "Yes", "No *", "yes/no",
                                   "0bdd2429-7b13-4142-9116-39dcd9c332e6", "question_4423018", "job[answers][0][text]"])
def test_internal_codes_are_not_questions(label):
    assert unreadable(label)


@pytest.mark.parametrize("label", ["LinkedIn", "Phone", "first_name", "B.Tech", "Are you 18 or older? *", "CGPA", "10th", "C++", "Node.js",
                                   "No of years", "U.S. citizen?", "Notice", "GPA/4.0", "jobTitle"])
def test_real_labels_are(label):
    assert not unreadable(label)


def test_ai_text_naming_tools_you_never_used_is_dropped():
    facts = '{"skills": ["python", "fastapi", "next.js", "langchain"]}'
    assert invented_tools("I built agents with LangChain and CrewAI. I deployed them on AWS.", facts) == ["crewai", "aws"]
    assert invented_tools("I've used Python, FastAPI and Next.js in my projects.", facts) == []
    assert invented_tools("I haven't used Docker yet, but I'm keen to learn it.", facts) == []
    assert invented_tools("Docker packages an app with its dependencies.", facts) == []
