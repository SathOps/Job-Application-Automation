from __future__ import annotations

import pytest

from app.apply.fill import choose_option


@pytest.mark.parametrize(("options", "wanted", "pick"), [
    (["Yes", "No"], "Yes", "Yes"),
    (["Yes, I am currently eligible to work in the country where this role is based.",
      "No, I am not currently eligible to work in the country where this role is based."], "No",
     "No, I am not currently eligible to work in the country where this role is based."),
    (["I have never been employed by Rubrik", "I am currently a full/part-time employee for Rubrik"], "No",
     "I have never been employed by Rubrik"),
    (["Experienced Professional", "College Grads / Fresher", "Student / College Intern"],
     ["Student (B.Tech CSE, final year)", "Student", "Fresher"], "Student / College Intern"),
    (["Company Website", "LinkedIn", "Referral", "Other"], ["Company careers page", "Company Website"], "Company Website"),
    (["Male", "Female", "Non-binary"], ["Male", "Man"], "Male"),
    (["Female", "Non-binary"], ["Male", "Man"], None),
    (["I am not a protected veteran", "I identify as one or more of the classifications of protected veteran"],
     ["I am not a protected veteran", "No"], "I am not a protected veteran"),
    (["Afghanistan +93", "India +91", "Indonesia +62"], ["India +91", "India"], "India +91"),
])
def test_choose_option(options, wanted, pick):
    assert choose_option(options, wanted) == pick


@pytest.mark.parametrize(("options", "wanted", "pick"), [
    (["Select One", "Immediate", "15 days", "30 days"], ["0", "Immediate"], "Immediate"),
    (["None", "1 month", "2 months"], "0", "None"),
    (["Less than 30 days", "30-60 days", "More than 60 days"], "0", "Less than 30 days"),
    (["0 - 15 days", "16 - 30 days"], "0", "0 - 15 days"),
    (["No notice period", "Serving notice"], "0", "No notice period"),
    (["Yes", "No"], "0", "No"),
    (["1 year", "2 years"], "0", None),                       # nothing there means zero: not guessed
    (["3-5 LPA", "5-7 LPA", "7-10 LPA", "10+ LPA"], "₹6 LPA (negotiable)", "5-7 LPA"),
    (["Below 5,00,000", "5,00,000 - 7,00,000", "Above 7,00,000"], "600000", "5,00,000 - 7,00,000"),
    (["Less than 10", "10 or more"], "12", None),
    (["Less than 10", "More than 10"], "12", "More than 10"),
])
def test_options_are_matched_by_meaning(options, wanted, pick):
    """You said: if the answer is 0 and the options say "None" / "No" / "Immediate", that still means 0."""
    assert choose_option(options, wanted) == pick
