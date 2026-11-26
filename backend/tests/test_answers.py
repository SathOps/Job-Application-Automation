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
