"""Answer rules for numbered, "What is your …" style questions (SmartRecruiters), names, and IDs the app never fills."""

from __future__ import annotations

import pytest

from app import tracker
from app.apply.answers import AnswerEngine, JobContext
from app.apply.formscan import Field
from app.profile import load_profile_with_raw
from tests.conftest import FIXTURE_PROFILE


@pytest.fixture
def engine(session):
    profile, raw = load_profile_with_raw(FIXTURE_PROFILE)
    profile = profile.model_copy(deep=True)  # the loaded profile is shared with other tests
    profile.identity.first_name, profile.identity.middle_name = "Test Middle", "Middle"
    profile.identity.first_name_alone = "Test"
    profile.targeting.focus_locations, profile.targeting.locations = ["Hyderabad"], ["Hyderabad", "Bangalore", "Abroad"]
    profile.targeting.min_ctc_lpa = 6
    return AnswerEngine(profile, raw, session, JobContext("Bosch", "AI Engineer", "Bangalore, India", "", "full_time", True))


def ask(engine, label, kind="combobox"):
    a = engine.answer(Field(key="k", label=label, kind=kind, required=True))
    return a.value if a else None


def test_numbered_what_is_your_questions(engine):
    assert ask(engine, "1. What is your preferred location? *") == {
        "type": "Hyderabad", "want": ["Hyderabad", "Bangalore", "Bengaluru"]}
    assert "BTech" in ask(engine, "2. What is your Qualification?")
    assert ask(engine, "3. Notice Period:")[0] == "Immediate"
    assert ask(engine, "4. What is your work experience?")[0] == "Fresher"
    assert ask(engine, "5. Have you been associated with Bosch earlier", "radio") == "No"
    assert ask(engine, "6. What is your Gender?")[0] == "Male"
    assert ask(engine, "7. What is your current Annual salary?", "number") == "0"
    assert ask(engine, "8. What is your expected Annual salary?", "number") == "600000"


def test_preferred_is_not_a_referral(engine):
    assert ask(engine, "Preferred work location", "text") == "Hyderabad, Bangalore, Bengaluru"
    assert ask(engine, "Were you referred by an employee?", "radio") == "No"


@pytest.mark.parametrize("label", ["9. What is your PAN card number?", "Aadhaar number", "Passport number",
                                   "Bank account number", "IFSC code", "Enter the OTP"])
def test_government_ids_and_secrets_are_never_filled(engine, session, label):
    q = tracker.record_question(session, label)
    tracker.answer_question(session, q, "SECRET123")
    assert ask(engine, label, "text") is None


def test_first_name_depends_on_a_middle_name_field(engine, session):
    q = tracker.record_question(session, "First Name")  # an older typed answer doesn't override the profile
    tracker.answer_question(session, q, "Someone Else")
    assert ask(engine, "First Name", "text") == "Test Middle"
    engine.see([Field(key="a", label="First name", kind="text"), Field(key="b", label="Middle Name", kind="text")])
    assert ask(engine, "First Name", "text") == "Test"
    assert ask(engine, "Middle Name", "text") == "Middle"
    assert ask(engine, "Last Name", "text") == "Person"


def test_desired_role_and_years_in_current_role(engine):
    want = ask(engine, "What is your primary role?")
    assert "Machine Learning Engineer" in want and "AI Engineer" in want
    assert ask(engine, "How many years of experience do you have in your current role?")[0] == "0"
    assert ask(engine, "How many years of experience do you have in Kubernetes?") is None  # a real skill: ask you


def test_not_currently_employed(engine):
    box = Field(key="c", label="I'm not currently employed", kind="checkbox")
    title, company = Field(key="t", label="Job title", kind="text"), Field(key="o", label="Company", kind="combobox")
    engine.see([title, company, box])
    assert engine.answer(box).value is True
    assert engine.answer(title).value == "SKIP" and engine.answer(company).value == "SKIP"
    assert ask(engine, "I currently work here", "checkbox") is False  # an employment-history box stays unticked


def test_assist_leaves_skipped_fields_out(client):
    fields = [{"key": "t", "label": "Job title", "kind": "text", "required": False, "options": []},
              {"key": "c", "label": "I'm not currently employed", "kind": "checkbox", "required": False, "options": []}]
    res = client.post("/api/assist/answers", json={"url": "https://example.com/onboarding", "page_title": "Profile",
                                                   "fields": fields}).json()
    assert [(a["key"], a["value"]) for a in res["answers"]] == [("c", True)]
    assert res["unresolved"] == []


def test_diversity_answers(engine):
    from app.apply.fill import choose_option
    assert ask(engine, "What is your gender?")[:2] == ["Male", "Man"]
    assert ask(engine, "Sexual orientation")[0] == "Straight"
    assert ask(engine, "Do you identify as LGBTQ+?", "radio") == "No"
    assert ask(engine, "Do you identify as transgender?", "radio") == "No"
    us = ["American Indian or Alaska Native", "Asian", "Black or African American", "White", "Decline to self-identify"]
    race = lambda opts: engine.answer(Field(key="r", label="Race / Ethnicity", kind="select", options=opts)).value  # noqa: E731
    assert race(us) == "Asian"
    assert race(["Chinese", "Indian", "Other"]) == "Indian"
    assert race(["East Asian", "South Asian", "White"]) == "South Asian"
    assert race(["Asian (including South Asian)", "Indian (South Asian)", "White"]) == "Indian (South Asian)"
    assert choose_option(us, ask(engine, "Race / Ethnicity")) == "Asian"  # no options known: the list still lands on Asian
    assert choose_option(["Gay", "Heterosexual", "Bisexual"], ask(engine, "What is your sexual orientation?", "select")) \
        == "Heterosexual"
