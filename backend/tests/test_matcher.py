from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from google.genai import errors

from app.matcher import (
    GeminiMatcher,
    KeywordMatcher,
    MatchInput,
    QuotaExhausted,
    _JobVerdict,
    candidate_brief,
    pacific_day,
)
from app.models import AiUsage
from app.profile import load_profile_with_raw
from tests.conftest import FIXTURE_PROFILE


def _job(ref, title, desc=""):
    return MatchInput(ref=ref, title=title, company="Acme", location="Hyderabad", job_type="internship",
                      description=desc)


def test_keyword_matcher(profile):
    res = KeywordMatcher(profile).match([
        _job(1, "Machine Learning Intern", "PyTorch, deep learning, transformers, NLP"),
        _job(2, "Backend Software Engineer", "Java, data structures, algorithms, microservices, SQL"),
        _job(3, "Store Manager", "Retail operations"),
    ])
    assert [r.role_family for r in res] == ["ai_ml_engineer", "software_engineer", None]
    assert res[0].score > 0.35


def test_candidate_brief_has_no_private_data():
    _, raw = load_profile_with_raw(FIXTURE_PROFILE)
    text = json.dumps(candidate_brief(raw))
    for secret in ("test@example.com", "90000", "1 Test Street", "Secret Ref", "SECRET-REG"):
        assert secret not in text
    assert "AI/ML Engineer" in text


class FakeModels:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def generate_content(self, *, model, contents, config):  # noqa: ARG002
        self.calls += 1
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        payload = json.loads(contents)
        return SimpleNamespace(parsed=r(payload), text=None)


def make_gemini(session, profile, responses, daily_limit=200):
    _, raw = load_profile_with_raw(FIXTURE_PROFILE)
    m = GeminiMatcher.__new__(GeminiMatcher)
    m.client = SimpleNamespace(models=FakeModels(responses))
    m.session = session
    m.daily_limit = daily_limit
    m.min_interval = 0
    m.batch_size = 2
    m.families = {f.key for f in profile.targeting.role_families}
    m.system = "x"
    m.model = m.name = "gemini-test"
    m.requests_made = 0
    m._last = 0.0
    return m


def verdicts(fam="ai_ml_engineer", score=0.9, entry=True):
    return lambda payload: [_JobVerdict(ref=j["ref"], role_family=fam, score=score, entry_level=entry,
                                        sponsorship="not_needed", reason="Good fit") for j in payload]


def test_gemini_batches_and_counts_usage(session, profile):
    m = make_gemini(session, profile, [verdicts(), verdicts(fam="made_up_family")])
    res = m.match([_job(1, "A"), _job(2, "B"), _job(3, "C")])
    assert m.client.models.calls == 2  # 3 jobs, batch size 2
    assert [r.role_family for r in res] == ["ai_ml_engineer", "ai_ml_engineer", None]  # unknown family -> None
    assert session.get(AiUsage, pacific_day()).requests == 2


def test_gemini_caps_non_entry_scores(session, profile):
    m = make_gemini(session, profile, [verdicts(score=0.95, entry=False)])
    assert m.match([_job(1, "A")])[0].score == 0.3


def test_gemini_stops_at_daily_budget(session, profile):
    m = make_gemini(session, profile, [verdicts()] * 5, daily_limit=1)
    with pytest.raises(QuotaExhausted):
        m.match([_job(1, "A"), _job(2, "B"), _job(3, "C")])
    assert m.client.models.calls == 1


def test_gemini_daily_429_marks_exhausted(session, profile):
    err = errors.ClientError(429, {"error": {"code": 429, "message": "Quota exceeded: requests per day",
                                             "status": "RESOURCE_EXHAUSTED"}})
    m = make_gemini(session, profile, [err])
    with pytest.raises(QuotaExhausted):
        m.match([_job(1, "A")])
    assert session.get(AiUsage, pacific_day()).exhausted is True
    assert m.remaining_today() == 0
