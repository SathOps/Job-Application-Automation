from __future__ import annotations

import pytest

from app import tracker
from app.models import AppStatus, JobStatus, QuestionStatus, SubmitMode


def _job(session, n=1, source="greenhouse", company="Acme", family="ai_ml_engineer"):
    job, _ = tracker.upsert_job(session, source=source, external_id=f"x{n}", url=f"https://e.com/{n}",
                                company=company, title="AI Intern", role_family=family)
    return job


def test_upsert_deduplicates_by_source_id_and_url(session):
    a, created_a = tracker.upsert_job(session, source="lever", external_id="1", url="https://e.com/a",
                                      company="A", title="T")
    b, created_b = tracker.upsert_job(session, source="lever", external_id="1", url="https://e.com/other",
                                      company="A", title="T")
    c, created_c = tracker.upsert_job(session, source="linkedin", external_id=None, url="https://e.com/a",
                                      company="A", title="T")
    assert created_a and not created_b and not created_c
    assert a.id == b.id == c.id


@pytest.mark.parametrize(("source", "company", "mode"), [
    ("greenhouse", "Acme", SubmitMode.MANUAL),      # the app never submits: you always do
    ("lever", "Acme", SubmitMode.MANUAL),
    ("linkedin", "Acme", SubmitMode.MANUAL),
    ("workday", "Acme", SubmitMode.MANUAL),
    ("greenhouse", "Google", SubmitMode.MANUAL),
])
def test_submit_mode(session, profile, source, company, mode):
    job = _job(session, source=source, company=company)
    app = tracker.create_application(session, job, profile)
    assert app.submit_mode == mode
    assert app.status == AppStatus.QUEUED
    assert job.status == JobStatus.APPLIED
    assert app.resume_file == "resumes/ai-ml-engineer.pdf"


def test_blacklisted_company_is_refused(session, profile):
    job = _job(session, company="Bad Corp Ltd")
    with pytest.raises(tracker.TransitionError):
        tracker.create_application(session, job, profile)


def test_status_flow_logs_events_and_sets_submitted_at(session, profile):
    app = tracker.create_application(session, _job(session), profile)
    tracker.set_status(session, app, AppStatus.SUBMITTED, "sent")
    assert app.submitted_at is not None
    tracker.set_status(session, app, AppStatus.INTERVIEW)
    tracker.set_status(session, app, AppStatus.INTERVIEW, "second round")  # repeated rounds are allowed
    kinds = [(e.kind, e.to_status) for e in app.events]
    assert kinds == [("created", "queued"), ("status", "submitted"), ("status", "interview"),
                     ("status", "interview")]


@pytest.mark.parametrize(("path", "bad"), [
    ([AppStatus.SUBMITTED, AppStatus.OFFER], AppStatus.QUEUED),
    ([], AppStatus.OFFER),
    ([AppStatus.WITHDRAWN], AppStatus.QUEUED),
])
def test_invalid_transitions_are_rejected(session, profile, path, bad):
    app = tracker.create_application(session, _job(session), profile)
    for step in path:
        tracker.set_status(session, app, step)
    with pytest.raises(tracker.TransitionError):
        tracker.set_status(session, app, bad)


def test_question_normalization_reuses_the_same_question(session, profile):
    app1 = tracker.create_application(session, _job(session, 1), profile)
    app2 = tracker.create_application(session, _job(session, 2), profile)
    q1 = tracker.record_question(session, "Why do you want to work here? *", application=app1)
    q2 = tracker.record_question(session, "why do you want to work here (required)", application=app2)
    assert q1.id == q2.id
    assert {a.id for a in q1.applications} == {app1.id, app2.id}
    assert tracker.known_answer(session, "Why do you want to work here?") is None


def test_answering_resumes_only_apps_with_no_pending_questions(session, profile):
    a = tracker.create_application(session, _job(session, 1), profile)
    b = tracker.create_application(session, _job(session, 2), profile)
    for app in (a, b):
        tracker.set_status(session, app, AppStatus.NEEDS_INPUT)
    shared = tracker.record_question(session, "Expected stipend?", application=a)
    tracker.record_question(session, "Expected stipend?", application=b)
    extra = tracker.record_question(session, "Notice period?", application=b)

    resumed = tracker.answer_question(session, shared, "₹15,000 per month")
    assert [x.id for x in resumed] == [a.id]
    assert a.status == AppStatus.QUEUED and b.status == AppStatus.NEEDS_INPUT

    resumed = tracker.answer_question(session, extra, "None")
    assert [x.id for x in resumed] == [b.id]
    assert shared.status == QuestionStatus.ANSWERED
    assert tracker.known_answer(session, "expected stipend") == "₹15,000 per month"


def test_empty_answer_is_rejected(session):
    q = tracker.record_question(session, "Anything?")
    with pytest.raises(ValueError):
        tracker.answer_question(session, q, "   ")


def test_applied_before_counts_only_sent_applications(session, profile):
    app = tracker.create_application(session, _job(session, 1, company="Orbit Analytics"), profile)
    assert tracker.applied_before(session, "orbit analytics") is False
    tracker.set_status(session, app, AppStatus.SUBMITTED)
    assert tracker.applied_before(session, "Orbit Analytics") is True
    assert tracker.applied_before(session, "Orbit") is False
