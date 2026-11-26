from __future__ import annotations

import json

import pytest

from app.profile import ai_safe_view, load_profile_with_raw, readiness, resume_coverage
from tests.conftest import FIXTURE_PROFILE


def test_ai_view_removes_every_private_field():
    _, raw = load_profile_with_raw(FIXTURE_PROFILE)
    safe = ai_safe_view(raw)
    dumped = json.dumps(safe)
    for secret in ("test@example.com", "90000", "1 Test Street", "2000-01-01", "SECRET-REG", "Secret Ref"):
        assert secret not in dumped
    assert "school" not in safe and "private" not in safe
    # non-private data survives, including list items that had a private sub-field
    assert safe["identity"]["full_name"] == "Test Person"
    assert [e["organization"] for e in safe["experience"]] == ["Example Org", "Self"]
    assert safe["education"][0]["cgpa"] == 8.0


def test_ai_view_does_not_mutate_the_loaded_profile():
    _, raw = load_profile_with_raw(FIXTURE_PROFILE)
    ai_safe_view(raw)
    assert raw["identity"]["email"] == "test@example.com"


@pytest.mark.parametrize(("company", "dream"), [
    ("Google", True), ("Google India Pvt Ltd", True), ("NVIDIA Corporation", True),
    ("nvidia", True), ("Goggle", False), ("Acme", False),
])
def test_dream_company_matching(profile, company, dream):
    assert profile.is_dream_company(company) is dream


def test_resume_coverage_and_readiness(profile, settings):
    _, raw = load_profile_with_raw(FIXTURE_PROFILE)
    cov = resume_coverage(profile, settings.resumes_dir)
    assert [(r["key"], r["present"]) for r in cov] == [("ai_ml_engineer", True), ("software_engineer", False)]
    issues = readiness(profile, raw, settings.resumes_dir)
    titles = [i["title"] for i in issues]
    assert "1 of 2 resumes missing" in titles
    assert "1 certificates have no year" in titles
