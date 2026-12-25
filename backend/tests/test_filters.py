from __future__ import annotations

import pytest

from app import filters
from app.models import JobType


@pytest.mark.parametrize(("title", "skip"), [
    ("Software Engineer Intern", None),
    ("AI Engineer, New Grad (2027)", None),
    ("Machine Learning Intern - Summer 2027", None),
    ("Associate Software Engineer", None),
    ("Software Engineer", None),
    ("Product Design Intern", None),
    ("Senior Software Engineer", "Senior / experienced role"),
    ("Staff ML Engineer", "Senior / experienced role"),
    ("Software Engineer II", "Senior / experienced role"),
    ("SDE 2", "Senior / experienced role"),
    ("Engineering Manager", "Senior / experienced role"),
    ("Director, Product Intern Programs", "Senior / experienced role"),
    ("Product Manager Intern", None),               # 'manager' is fine for an intern role
    ("Sales Development Representative", "Role type you never apply to (sales)"),
    ("Account Executive, Mid-Market", "Role type you never apply to (sales)"),
    ("Customer Support Associate", "Role type you never apply to (bpo)"),
    ("QA Engineer", "Role type you never apply to (testing-only)"),
    ("SDET Intern", "Role type you never apply to (testing-only)"),
    ("PhD Intern, AI ML in Wireless", "Needs a PhD / master's / MBA"),
    ("Associate Recruiter", "Not one of your role families"),
    ("Payroll Analyst", "Not one of your role families"),
    ("ASIC Verification Intern", "Not one of your role families"),
    ("Agent Developer Test III", "Senior / experienced role"),
    ("Intermediate Backend Engineer, India", "Senior / experienced role"),
    ("Product Management - Lending | Experience : 4 -8 yrs", "Needs 4+ years of experience"),
    ("Business Analytics | Experience: 5-7 yrs", "Needs 5+ years of experience"),
    ("Software Engineer (0-1 years)", None),
    ("Referral- Dummy ID", "Not a real opening"),
    ("Test job - do not apply", "Not a real opening"),
])
def test_title(profile, title, skip):
    assert filters.check_title(title, profile) == skip


@pytest.mark.parametrize(("location", "remote", "ok", "india", "rank"), [
    ("Hyderabad, Telangana, India", False, True, True, 0),
    ("Gurugram, India", False, True, True, 2),          # Delhi NCR alias
    ("Bengaluru, Karnataka", False, True, True, 3),
    ("Chennai, India", False, True, True, 3.5),         # other Indian city: after your list, before Abroad
    ("Remote - India", True, True, True, 3.5),
    ("Remote", True, True, False, 3.5),
    ("San Francisco, CA", False, True, False, 4),       # Abroad is last
    ("", False, True, False, 6),                        # unknown location: kept, lowest
])
def test_location(profile, location, remote, ok, india, rank):
    v = filters.check_location(location, remote, profile)
    assert (v.ok, v.is_india, v.location_rank) == (ok, india, rank)


def test_every_india_location_outranks_abroad(profile):
    abroad = filters.check_location("London, UK", False, profile).location_score
    for city in ("Hyderabad", "Pune", "New Delhi", "Bangalore", "Kochi, India", "Remote - India"):
        assert filters.check_location(city, False, profile).location_score > abroad, city


def test_location_abroad_refused_when_not_in_preferences(profile):
    p = profile.model_copy(deep=True)
    p.targeting.locations = ["Hyderabad", "Pune"]
    assert not filters.check_location("London, UK", False, p).ok
    assert filters.check_location("Hyderabad", False, p).location_score > filters.check_location("Pune", False, p).location_score



@pytest.mark.parametrize(("location", "remote", "ok"), [
    ("Chennai", False, False),
    ("Chennai, Tamil Nadu, India", False, False),
    ("Chennai, India (India)", False, False),
    ("Madras", False, False),
    ("Chennai", True, True),                                            # a remote role just tagged Chennai
    ("Bangalore, Karnataka, India | Chennai, Tamil Nadu, India", False, True),  # also lists a city you want
    ("Chennai, Cochin, Hyderabad, Noida, Pune", False, True),
    ("Chennai / Kolkata", False, True),
    ("Hyderabad", False, True),
])
def test_cities_you_never_want_are_skipped(profile, location, remote, ok):
    p = profile.model_copy(deep=True)
    p.targeting.avoid_locations = ["Chennai"]
    v = filters.check_location(location, remote, p)
    assert v.ok == ok
    if not ok:
        assert "Chennai" in v.reason

@pytest.mark.parametrize(("text", "years"), [
    ("You have 3+ years of experience building APIs.", 3),
    ("Experience: 0-1 years. Strong Python.", 0),
    ("2 to 4 years of professional experience in ML", 2),
    ("5+ years of experience preferred. 1+ years of experience required.", 1),
    ("Bonus: 4 years experience with Kubernetes", None),
    ("We have been around for 10 years.", None),
])
def test_min_years(text, years):
    assert filters.min_years_required(text) == years


def test_full_check_rules(profile):
    ok = filters.check_full("Software Engineer", "Hyderabad, India", False,
                            "Requirements: 0-1 years of experience with Python.", None, None, profile)
    assert ok.ok and ok.job_type == JobType.FULL_TIME and ok.is_india
    senior = filters.check_full("Software Engineer", "Hyderabad", False,
                                "You have 4+ years of experience in backend development.", None, None, profile)
    assert not senior.ok and "4+ years" in senior.reason
    intern_years = filters.check_full("Data Science Intern", "Pune", False,
                                      "Ideal candidates have 3+ years of experience.", None, "Intern", profile)
    assert intern_years.ok  # years rules don't apply to internships
    abroad_plain = filters.check_full("Software Engineer", "Palo Alto, CA", False, "Build storage.", None, None, profile)
    assert not abroad_plain.ok and "graduate" in abroad_plain.reason
    abroad_grad = filters.check_full("Software Engineer, New Grad (2027)", "London, UK", False, "Build.", None, None, profile)
    assert abroad_grad.ok
    visa = filters.check_full("AI Engineer, New Grad", "New York, NY", False,
                              "We are unable to sponsor visas for this role.", None, None, profile)
    assert not visa.ok and "sponsor" in visa.reason
    visa_india = filters.check_full("AI Engineer, New Grad", "Bengaluru, India", False,
                                    "We are unable to sponsor visas for this role.", None, None, profile)
    assert visa_india.ok  # sponsorship is irrelevant in India
    us_student = filters.check_full("Software Engineer Intern", "Seattle, WA", False,
                                    "You are currently enrolled in a U.S. university pursuing a BS.", None, None, profile)
    assert not us_student.ok


@pytest.mark.parametrize(("title", "text", "comp", "low"), [
    ("ML Intern", "Stipend: ₹10,000 per month", None, True),
    ("ML Intern", "Stipend: Rs. 25k/month", None, False),
    ("ML Intern", "", "₹ 6,500 - 8,000 /month", True),          # Internshala range: top end below ₹15k
    ("ML Intern", "", "₹ 10,000 - 20,000 /month", False),       # top end above ₹15k
    ("UI/UX Designer Intern", "", "₹2,000 – ₹5,000 • No equity", True),   # Wellfound internship, no period
    ("Software Engineer", "", "₹1.2L – ₹1.8L • No equity", True),         # Wellfound lakhs per year
    ("Software Engineer", "", "₹9.6L – ₹12L • No equity", False),
    ("Product Designer", "", "INR 25000–25000 per annum", True),          # Unstop: 0.25 LPA
    ("Software Engineer", "", "₹3L – ₹5L", False),
    ("ML Intern", "", "INR 12,000 / month", True),
    ("Software Engineer", "CTC: 2.4 LPA", None, True),
    ("Software Engineer", "CTC: 3 - 6 LPA", None, False),
    ("Software Engineer", "Salary $120,000", None, False),     # non-INR: not judged
])
def test_pay(profile, title, text, comp, low):
    v = filters.check_full(title, "Hyderabad", False, text, comp, None, profile)
    assert (not v.ok) is low


def test_teaching_roles_and_mass_listings_are_skipped(profile):
    from app.filters import check_title, mass_listing

    assert check_title("Generative AI Trainer Intern", profile) == "Teaching / training role, not engineering"
    assert check_title("Machine Learning Intern", profile) is None
    many = "Chennai, Coimbatore, Erode, Khammam, Kurnool, Madurai"
    assert mass_listing(many, "internshala") == "Mass listing across many cities"
    assert mass_listing(many, "greenhouse") is None and mass_listing("Hyderabad, Pune", "internshala") is None


def test_lists_with_no_job_behind_them_are_skipped(profile):
    for title in ("Talent Community", "Join our Talent Network", "Didn't Find the Right Role? Let's Talk"):
        assert filters.check_title(title, profile) == "Not a real opening"


def test_teaching_and_quality_analyst_titles_are_skipped(profile):
    assert filters.check_title("Teaching Intern", profile) == "Teaching / training role, not engineering"
    assert filters.check_title("Quality Analyst Intern", profile) == "Role type you never apply to (testing-only)"


@pytest.mark.parametrize("title,skip", [
    ("Social Media Executive", True), ("Brand & Marketing Intern", True), ("Business Operations Specialist", True),
    ("MIS Intern", True), ("Mission Control Software Intern", False), ("MLOps Intern", False), ("AI Intern", False),
    ("Creative Designer - Marketing & Product", False), ("Software Engineer, Marketing Platform", False),
    ("Machine Learning Operations Engineer", False),
])
def test_kinds_of_work_you_never_want(profile, title, skip):
    profile = profile.model_copy(deep=True)
    profile.targeting.avoid_roles = ["Sales", "Marketing", "Social Media", "Operations", "MIS"]
    assert bool(filters.check_title(title, profile)) == skip


@pytest.mark.parametrize("title,skip", [
    ("Junior DevOps Engineer", True), (".NET Development Intern", True), ("Dot Net Developer Trainee", True),
    ("PHP Developer Intern", True), ("PHP and Python Internship", False), ("Software Engineer Intern", False),
])
def test_titles_built_on_something_you_dont_do(profile, title, skip):
    profile = profile.model_copy(deep=True)
    profile.targeting.avoid_tech = ["DevOps", ".NET", "Dot Net", "PHP"]
    profile.skills = {"languages": {"strong": ["Python"]}}
    assert bool(filters.check_title(title, profile)) == skip
