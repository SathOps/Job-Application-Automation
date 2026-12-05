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
    assert ask(engine, "3. Notice Period:")[:2] == ["0", "Immediate"]  # 0 days (you said), which also picks "Immediate"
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


def test_campus_style_education_section(engine):
    from app.apply.fill import choose_option
    sel = lambda label, opts, kind="select": choose_option(opts, ask(engine, label, kind))  # noqa: E731
    assert sel("Education Type", ["Diploma", "Under Graduate", "Post Graduate"]) == "Under Graduate"
    assert sel("Degree", ["B.E.(Bachelor of Engineering)", "B.Tech.(Bachelor of Technology)", "B.Sc"]) == \
        "B.Tech.(Bachelor of Technology)"
    assert sel("Percentage/CGPA", ["Percentage", "CGPA"], "radio") == "CGPA"
    assert ask(engine, "CGPA Out Of", "text") == "10"
    assert ask(engine, "CGPA", "text").startswith(str(engine.edu["cgpa"]))
    engine.edu["end"] = "2027-05"
    assert sel("Year Of Passing", ["2025", "2026", "2027", "2028"]) == "2027"


def test_campus_extras(engine):
    assert ask(engine, "Standing Backlog")[0] == "0"
    assert ask(engine, "Number of active backlogs", "number") == "0"
    assert ask(engine, "Is your graduation Full-Time or Part-Time mode?")[0] == "Full-Time"
    assert "Machine Learning Engineer" in ask(engine, "Interested Roles")
    skills = ask(engine, "Primary Skills")
    assert skills["multi"] and skills["want"][0] == "Python"
    assert ask(engine, "Primary Skills", "text").startswith("Python, Machine Learning")


def test_offer_in_hand_and_cgpa_with_its_own_scale_box(engine):
    assert ask(engine, "Do you currently hold any offer in hand?") == "No"
    assert ask(engine, "CGPA", "text") == "8.0/10"
    engine.see([Field(key="a", label="CGPA", kind="text"), Field(key="b", label="CGPA Out Of", kind="text")])
    assert ask(engine, "CGPA", "text") == "8.0"
    assert ask(engine, "CGPA Out Of", "text") == "10"



@pytest.mark.parametrize("label", ["GPA (out of 4.0)", "GPA out of 4", "Cumulative GPA on a 4.0 scale", "GPA/4",
                                   "Undergraduate GPA (4-point scale)", "CGPA (Max 4.0)"])
def test_gpa_on_a_four_point_scale_is_converted(engine, label):
    assert ask(engine, label, "text") == "3.20"  # the fixture's 8.0/10 on a 4.0 scale


def test_a_four_point_gpa_box_is_not_mistaken_for_the_scale_box(engine):
    engine.see([Field(key="a", label="CGPA", kind="text"), Field(key="b", label="GPA (out of 4)", kind="text")])
    assert ask(engine, "CGPA", "text") == "8.0/10"
    assert ask(engine, "GPA Scale", "text") == "10"

def _school_engine(engine):
    engine.raw = {**engine.raw, "school": {"class_10": {"board": "CBSE", "school": "Sample School", "year": "2019-2020",
                                                        "percentage": 72.0},
                                           "class_12": {"board": "ISC", "school": "Example High", "year": "2021-2022",
                                                        "percentage": 65.5}}}
    engine.edu["end"] = "2027-05"
    return engine


def test_previous_education_blocks_use_school_records(engine):
    from app.apply.fill import choose_option
    e = _school_engine(engine)
    blocks = ["Previous Education 1", "Previous Education 2"]
    labels = [("Education Type", "select"), ("Year Of Passing", "select"), ("Percentage/CGPA", "radio"),
              ("Percentage", "text")]
    fields = [Field(key=f"{b}{l}", label=l, kind=k, section=b) for b in blocks for l, k in labels]
    fields.insert(0, Field(key="ug", label="Year Of Passing", kind="select", section="Education Details"))
    e.see(fields)
    got = {f.key: e.answer(f).value for f in fields}
    assert choose_option(["10th", "12th/Diploma", "Under Graduate"], got["Previous Education 1Education Type"]) == "10th"
    assert choose_option(["10th", "12th/Diploma", "Under Graduate"], got["Previous Education 2Education Type"]) \
        == "12th/Diploma"
    assert got["Previous Education 1Year Of Passing"] == ["2020"] and got["Previous Education 2Year Of Passing"] == ["2022"]
    assert got["Previous Education 1Percentage/CGPA"][0] == "Percentage"
    assert got["Previous Education 1Percentage"] == "72" and got["Previous Education 2Percentage"] == "65.5"
    assert got["ug"][0] == "2027"  # the degree block is untouched


def test_block_level_follows_what_education_type_shows(engine):
    e = _school_engine(engine)
    fields = [Field(key="t", label="Education Type", kind="select", section="Previous Education 1", value="12th/Diploma"),
              Field(key="p", label="Percentage", kind="text", section="Previous Education 1")]
    e.see(fields)
    assert e.answer(fields[1]).value == "65.5"


def test_labels_name_the_school_level(engine):
    e = _school_engine(engine)
    assert ask(e, "10th Percentage", "text") == "72"
    assert ask(e, "Class XII board") == ["ISC", "Council for the Indian School Certificate Examinations", "CISCE"]
    assert ask(e, "12th year of passing", "text") == "2022"
    assert ask(e, "Do you have 10+ years of experience?", "radio") != "72"


def test_sweep_of_common_student_questions(engine):
    from app.apply.fill import choose_option
    e = _school_engine(engine)
    e.raw = {**e.raw, "skills": {"languages": {"strong": ["Python"], "comfortable": ["Java"]}},
             "achievements": {"competitions": ["National hackathon (participant)"], "certifications": []}}
    e.edu["start"] = "2023-08"
    sel = lambda label, opts, kind="select": choose_option(opts, ask(e, label, kind))  # noqa: E731
    assert ask(e, "Percentage", "text") is None          # a CGPA is never passed off as a percentage
    assert ask(e, "Programming languages known", "text") == "Python, Java"
    assert ask(e, "College Email ID", "email") is None
    assert ask(e, "Diploma percentage", "text") == "N/A"
    assert sel("Passout year", ["2026", "2027"]) == "2027"
    assert sel("Course", ["MCA", "B.Tech", "M.Tech"]) == "B.Tech"
    assert sel("Qualification / Category", ["PhD", "UG/PG", "Research Assistant"], "radio") == "UG/PG"
    assert ask(e, "Internship Duration", "text").startswith("Flexible")
    assert sel("Any gap in education?", ["Yes", "No"], "radio") == "No"
    assert ask(e, "Total Experience (in years)", "number") == "0"
    assert sel("Are you a fresher or experienced?", ["Fresher", "Experienced"], "radio") == "Fresher"
    assert sel("Are you related to any employee?", ["Yes", "No"], "radio") == "No"
    assert sel("Can you join immediately?", ["Yes", "No"], "radio") == "Yes"
    assert sel("Have you participated in hackathons?", ["Yes", "No"], "radio") == "Yes"
    rate = Field(key="r", label="Rate your Python skills (1-5)", kind="select", options=["1", "2", "3", "4", "5"])
    assert e.answer(rate).value == "4"
    assert ask(e, "Rate your Rust skills (1-5)", "select") is None  # not in your profile: asked
    assert ask(e, "Roll number", "text") == "SECRET-REG"
    assert ask(e, "Do you have 10+ years of experience?", "radio") != "72"



class _FakeWriter:
    calls = 0

    def write(self, *a, **k):  # noqa: ANN002, ANN003
        self.calls += 1
        return "I am a final-year B.Tech student..."


def test_wellfound_primary_location_box_gets_your_city_not_an_essay(engine):
    engine.writer = _FakeWriter()
    label = "Your primary location is too broad. Update to a more specific location."
    combo = ask(engine, label, "combobox")
    assert combo["type"] == engine.p.identity.city
    assert ask(engine, label, "text").startswith(engine.p.identity.city)
    assert ask(engine, "Primary location", "text").startswith(engine.p.identity.city)


@pytest.mark.parametrize("label", ["Please enter a valid value for this field", "Search for a company or school",
                                   "Native town"])
def test_the_ai_never_writes_into_warnings_or_place_boxes(engine, label):
    engine.writer = _FakeWriter()
    assert ask(engine, label, "text") is None
    assert engine.writer.calls == 0


def test_the_ai_still_answers_real_questions_that_mention_places(engine):
    engine.writer = _FakeWriter()
    assert ask(engine, "Tell us about a search or ranking system you built", "textarea").startswith("I am")



def test_a_question_mentioning_a_phone_camera_never_gets_your_number(engine):
    label = ("Given a large dataset of unlabelled images of sneakers captured on a phone camera, how would you filter "
             "out images which are blurred/out of focus? *")
    assert ask(engine, label, "textarea") is None
    assert ask(engine, "Phone number", "text") == "9000000000"   # the number alone, no +91 (2026-12-05)
    assert ask(engine, "Mobile", "tel") == "9000000000"


class _FakeChooser(_FakeWriter):
    def __init__(self, picks):
        self.picks = picks

    def choose(self, question, options, job, *, multi):  # noqa: ANN001, ARG002
        self.calls += 1
        return [o for o in options if o in self.picks] or None


def test_ai_chooses_from_real_options_only(engine):
    engine.writer = _FakeChooser(["Built several projects with them", "Made up option"])
    f = Field(key="k", label="What is your proficiency in PyTorch and Python?", kind="combobox",
              options=["Never used them", "Used them in a course", "Built several projects with them"])
    a = engine.ai_choose(f)
    assert a.value == "Built several projects with them" and a.source == "ai"
    engine.writer = _FakeChooser([])
    assert engine.ai_choose(f) is None                       # the profile doesn't settle it: you answer
    sensitive = Field(key="k", label="PAN card number", kind="select", options=["A", "B"])
    assert engine.ai_choose(sensitive) is None


@pytest.mark.parametrize(("raw", "clean"), [
    ("What interests you about working for this company?* This question is required",
     "What interests you about working for this company?"),
    ("What is your proficiency in PyTorch and Python?* -", "What is your proficiency in PyTorch and Python?"),
    ("Phone number * Please enter a valid phone number", "Phone number"),
    ("Cover letter This field is required.", "Cover letter"),
    ("First name", "First name"),
])
def test_site_validation_messages_are_not_part_of_the_question(raw, clean):
    assert Field(key="k", label=raw, kind="text").clean_label == clean


def test_why_this_company_is_written_by_ai_and_never_reused(engine, session):
    from app import tracker

    engine.writer = _FakeWriter()
    label = "What interests you about working for this company?* This question is required"
    q = tracker.record_question(session, "What interests you about working for this company?")
    tracker.answer_question(session, q, "I love Artha Labs")   # an old answer written for one company
    assert ask(engine, label, "textarea").startswith("I am")    # the AI writes it fresh for this company



@pytest.mark.parametrize(("location", "india", "ticked"), [
    ("Bangalore, India", True, False), ("San Francisco, CA", False, True), ("London, UK", False, True)])
def test_sponsorship_tick_box_is_truthful(session, location, india, ticked):
    from app.profile import load_profile_with_raw
    from tests.conftest import FIXTURE_PROFILE

    p, raw = load_profile_with_raw(FIXTURE_PROFILE)
    e = AnswerEngine(p, raw, session, JobContext("X", "SWE Intern", location, "", "internship", india))
    label = ("Will you require company sponsorship now or in the future to maintain or extend your current work "
             "authorization status? — on")
    assert ask(e, label, "checkbox") is ticked



def _job_engine(session, location, india):
    from app.profile import load_profile_with_raw
    from tests.conftest import FIXTURE_PROFILE

    p, raw = load_profile_with_raw(FIXTURE_PROFILE)
    raw = {**raw, "education": [{**(raw.get("education") or [{}])[0], "end": "2027-05", "cgpa": 8.0, "cgpa_scale": 10}]}
    return AnswerEngine(p, raw, session, JobContext("Acme", "SWE Intern", location, "", "internship", india))


@pytest.mark.parametrize(("label", "kind", "india_answer", "us_answer"), [
    ("Are you currently authorized to work in the US? — on", "checkbox", False, False),
    ("Are you legally authorized to work in the country where this role is located? — on", "checkbox", True, False),
    ("Do you have legal authorization to work in the geographic region specified for the internship?", "combobox",
     "Yes", "No"),
    ("Are you currently eligible to work in the country to which you are applying? — on", "checkbox", True, False),
])
def test_work_authorization_follows_the_jobs_country(session, label, kind, india_answer, us_answer):
    def one(e):
        v = ask(e, label, kind)
        return v
    assert one(_job_engine(session, "Hyderabad, India", True)) == india_answer
    assert one(_job_engine(session, "San Francisco, CA", False)) == us_answer


def test_generic_screening_questions(session):
    e = _job_engine(session, "San Francisco, CA", False)
    sms = Field(key="k", label="Phone", kind="radio", required=True,
                options=["Yes - I consent to receiving SMS text messages", "No - I do not consent to receiving SMS text messages"])
    assert e.answer(sms).value == "No"
    assert ask(e, "What pronouns do you use? — He/him", "checkbox") is True
    assert ask(e, "What pronouns do you use? — She/her", "checkbox") is False
    assert ask(e, "Degree Type — Undergraduate/Bachelors", "checkbox") is True
    assert ask(e, "Degree Type — Master's", "checkbox") is False
    assert ask(e, "Are you a current government official or were you one in the last five years?") == "No"
    assert ask(e, "Are you a close relative of a government official?") == "No"  # you said: no such relatives (2026-11-30)
    assert ask(e, "Are you currently an employee of a WPP agency?") == "No"
    assert ask(e, "I confirm that my graduation date will be either Fall 2026 or Spring 2027") == "Yes"
    assert ask(e, "I'm a current student aiming to complete my degree in either Fall 2027 or Spring 2028.") == "No"
    assert ask(e, "Are you willing to work four days per week in our San Francisco office?") == "Yes"
    assert ask(e, "Are you currently based in the United States? — on", "checkbox") is False
    assert ask(e, "Privacy disclosure")[0] == "Yes"
    assert ask(e, "Do you allow us to provide you TEXT/SMS updates of your interview process?") == "No"
    assert ask(e, "If available immediately, what was your last working day in the previous organisation?",
               "text").startswith("Not applicable")
    gpa = Field(key="k", label="What is your GPA?", kind="radio", required=True,
                options=["2.4 or below", "2.5 - 2.7 (out of 4.0)", "2.8 - 3.0 (out of 4.0)", "3.1 - 3.3 (out of 4.0)",
                         "3.4 - 3.5 (out of 4.0)", "3.6 or above (out of 4.0)"])
    assert e.answer(gpa).value == ["3.1 - 3.3 (out of 4.0)"]                     # 8.0/10 = 3.2/4
    assert ask(e, "What is your cumulative GPA in percentage?") is None             # a CGPA is never a percentage



def test_confirm_only_lists_get_the_confirm_wording(session):
    from app.apply.fill import choose_option

    e = _job_engine(session, "San Francisco, CA", False)
    f = Field(key="k", label="I confirm all answers provided by me within this application are true and correct.",
              kind="combobox", required=True, options=["Confirmed"])
    assert choose_option(f.options, e.answer(f).value) == "Confirmed"


def test_sponsorship_with_non_yes_no_options(session):
    from app.apply.fill import choose_option

    us = _job_engine(session, "San Francisco, CA", False)
    us.p = us.p.model_copy(update={"work_authorization": {"needs_sponsorship": {"India": False, "United States": False,
                                                                                "other_countries": True}}})
    uk = _job_engine(session, "London, UK", False)
    f1 = Field(key="k", label="Will you now or at any time in the future require sponsorship for employment visa status (e.g. H1B, OPT)?",
               kind="radio", required=True, options=["OPT", "H1B", "TN", "None", "Other"])
    f2 = Field(key="k", label="Do you now, or will you in the future, require sponsorship for employment visa status to work legally for our company?",
               kind="combobox", required=True, options=["Citizen", "Permanent Resident", "Visa Holder", "Require Sponsorship"])
    assert choose_option(f1.options, us.answer(f1).value) == "None"            # US: no sponsorship needed
    assert choose_option(f2.options, uk.answer(f2).value) == "Require Sponsorship"


@pytest.mark.parametrize("label", [
    "Have you worked at Snowflake in the past in a Full-time, Part-time, contractor or Intern capacity?",
    "Have you been employed by Tower Research Capital before?",
    "Please confirm if you are currently or formerly have been associated with Deloitte or any of its subsidiary entities",
    "Are you a former employee of Acme?",
])
def test_never_worked_at_the_company_before(session, label):
    assert ask(_job_engine(session, "San Francisco, CA", False), label) == "No"


def test_certify_everything_is_true(session):
    e = _job_engine(session, "San Francisco, CA", False)
    assert ask(e, "I certify that all information I have provided in order to apply for this position with Akuna is "
                  "true, complete, and accurate.") == "Yes"



@pytest.mark.parametrize("label", ["Do you reside in the location for this job posting or within commutable distance?",
                                   "Are you currently based in the United States?"])
def test_not_living_there_but_open_to_relocating(session, label):
    from app.apply.fill import choose_option

    e = _job_engine(session, "London, UK", False)
    assert ask(e, label, "text").startswith("No, but I'm open to relocating")
    f = Field(key="k", label=label, kind="radio", required=True, options=["Yes", "No, but I am willing to relocate", "No"])
    assert choose_option(f.options, e.answer(f).value) == "No, but I am willing to relocate"
    assert ask(e, label + " — on", "checkbox") is False
    assert ask(e, "Are you open to relocating to Berlin?") == "Yes"
    assert ask(e, "Are you comfortable working from our Singapore office?") == "Yes"



def test_how_did_you_hear_is_always_other(engine, session):
    """Your standing choice (2026-11-30): every "How did you hear about us?" gets Other, even after a different
    answer was saved for one company."""
    q = tracker.record_question(session, "How did you hear about this opportunity?")
    tracker.answer_question(session, q, "Search engine")
    session.commit()
    for label in ("How Did You Hear About Us?*", "How did you hear about this opportunity?",
                  "How did you first hear about Akuna?", "Referral source", "Where did you find this job?"):
        got = ask(engine, label)
        assert (got[0] if isinstance(got, list) else got) == "Other", (label, got)


def test_relatives_of_officials_and_agency_questions(engine):
    """State Street-style questions (you said: no such relatives; you apply directly)."""
    assert ask(engine, "Are you a relative of a current Public Official?") == "No"
    assert ask(engine, "Are you a relative of a current senior level person or senior commercial person for a company "
                       "other than State Street? (e.g. Chief Executive Officer, Chief Financial Officer)") == "No"
    assert ask(engine, "If yes, what is your relationship with this individual? Enter N/A if not applicable.",
               "textarea") == "N/A"
    assert ask(engine, "If yes, please list the institution name and level of the individual. Enter N/A if not "
                       "applicable.", "textarea") == "N/A"
    assert ask(engine, "If yes, please explain.", "textarea") is None  # a follow-up about something else: not guessed
    name = ask(engine, "Enter your name (required) and the name of your agency (if applicable) or N/A.", "textarea")
    assert name.endswith("; agency: N/A") and not name.startswith("N/A")
    f = Field(key="k", label="Please select one of the below options:", kind="combobox", required=True,
              options=["I am an agency submitting a candidate", "I am applying directly as an individual candidate"])
    assert engine.answer(f).value == "I am applying directly as an individual candidate"


def test_salary_notice_and_relocation_standing_answers(engine):
    """6 LPA negotiable everywhere (600000 where only digits fit), notice period 0, relocation needed only outside
    your own city."""
    engine.forms = {**engine.forms, "expected_salary_lpa": 6, "notice_period_days": 0}
    assert ask(engine, "What is your salary expectation for the role you are applying to?", "textarea") == "₹6 LPA (negotiable)"
    assert ask(engine, "Expected CTC (in numbers)", "text") == "600000"
    assert ask(engine, "Expected salary", "number") == "600000"
    assert ask(engine, "Please detail the duration of your notice period?", "text") == "0"
    reloc = "Are you willing to relocate at your own expense to the job location?"
    assert ask(engine, reloc) == "Yes"                                     # the job is in Bangalore
    engine.job = engine.job.__class__(**{**engine.job.__dict__, "location": "Hyderabad, Telangana, India"})
    engine.ident.city = "Hyderabad"
    assert ask(engine, reloc)[0] == "Not applicable"                       # you already live there
    assert ask(engine, reloc, "text").startswith("Not needed")


def test_previous_companies_list_is_left_unticked(engine):
    f = Field(key="k", label="Please select if you have worked previously for any of the following companies (multi select):",
              kind="checkbox_group", required=False, options=["Ernest & Young (EY)", "Cognizant", "Oracle"])
    assert engine.answer(f).value == "SKIP"


def test_contact_and_standing_answers_ignore_saved_answers(engine, session):
    """A "Phone" once got saved with the WhatsApp-consent text next to it; salary / relocation / work authorization
    depend on the job. None of these ever come from a saved answer."""
    for label, bad in [("Phone", "Yes - I consent to receiving WhatsApp messages"), ("Expected CTC(INR):", "300000"),
                       ("Are you legally authorized to work in the country where this role is located?", "Maybe")]:
        tracker.answer_question(session, tracker.record_question(session, label), bad)
    session.commit()
    assert ask(engine, "Phone", "text") != "Yes - I consent to receiving WhatsApp messages"
    assert ask(engine, "Expected CTC(INR):", "text") != "300000"
    assert ask(engine, "Are you legally authorized to work in the country where this role is located?") == "Yes"


@pytest.mark.parametrize(("label", "kind", "want"), [
    ("When would you be available if an offer was accepted?", "combobox", "Immediately"),
    ("When are you available to start?", "text", "Immediately"),
    ("When are you available for a 6-month internship?", "text", "Immediately"),
    ("How soon can you join?", "text", "Immediately"),
    ("Availability to join (in days)", "number", "0"),
    ("Are you available to start immediately?", "combobox", "Yes"),
])
def test_you_are_available_immediately(engine, label, kind, want):
    """Your standing answer (2026-12-05): available immediately, however the question asks it."""
    got = ask(engine, label, kind)
    assert (got[0] if isinstance(got, list) else got) == want


def test_available_date_is_today(engine):
    from datetime import date
    assert ask(engine, "Date available", "date") == date.today().isoformat()


def test_local_names_and_phone_parts(engine):
    """Workday's "Local Given Name(s)" / "Local Family Name"; phone device type Main, India (+91) in its own box,
    the number alone (never with +91), and no extension (2026-12-05)."""
    assert ask(engine, "Local Given Name(s)", "text") == engine.ident.first_name
    assert ask(engine, "Local Family Name", "text") == engine.ident.last_name
    assert ask(engine, "Phone Device Type")[0] == "Main"
    assert ask(engine, "Country/Region Phone Code")[0] == "India (+91)"
    number = ask(engine, "Phone Number", "text")
    assert number.isdigit() and not number.startswith("91") or len(number) == 10
    assert "+" not in number
    assert ask(engine, "Phone Extension", "text") == "SKIP"


def test_fresher_family_and_future_roles(engine):
    """2026-12-05: you're a fresher (no government or company jobs, no conflicts), your family works only at
    two companies (made-up names here), and you want to be considered for future roles in your country."""
    engine.forms = {**engine.forms, "family_employers": ["Acme Bank", "ShopCo"]}
    engine.raw = {**engine.raw, "skills": {"languages": {"strong": ["Python"]}}}
    no = ["Within the past 5 years, have you been employed by the federal or any state or local government or public "
          "institution within Australia, United Kingdom, United States and/or Vietnam?",
          "Conflict of Interest Question 1: HP Policy prohibits employees from engaging in activities that pose a "
          "conflict(s) of interest. Please advise if you would be engaging in any of the above listed situations.",
          "Whether you have served or are serving in a government or public body that has regulatory authority over HP.",
          "Do you have any relatives currently employed by Bosch?", "are you an existing Bosch employee?",
          "Are you located in US?", "Do you have a family member who works at a competitor of Bosch?",
          "Would you like to receive SMS updates about your application?"]
    for label in no:
        assert ask(engine, label) == "No", label
    assert ask(engine, "Have you previously worked with Python?") == "Yes"
    assert ask(engine, "Does a family member of yours work at Acme Bank?") == "Yes"
    engine.job = engine.job.__class__(**{**engine.job.__dict__, "company": "ShopCo"})
    assert ask(engine, "Do you have any relatives currently employed by ShopCo?") == "Yes"
    assert ask(engine, "Conflict of interest: do you have a family member in a substantial role at ShopCo?") is None
    opts = ["Option 1: Only consider and contact me for my current application; I do not want to be considered for "
            "future recruitment processes.",
            "Option 2: Contact and consider me for future recruitment processes in my country.",
            "Option 3: Contact and consider me for future recruitment processes globally."]
    f = Field(key="k", label="Choose how you would like your personal data to be used for future recruitment processes.",
              kind="combobox", required=True, options=opts)
    assert engine.answer(f).value[0].startswith("Option 2")
