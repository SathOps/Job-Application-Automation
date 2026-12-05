"""Closed postings and postings only open to people living elsewhere are never suggested (2026-12-05)."""

from __future__ import annotations

import httpx
import pytest

from app import filters, openness, tracker
from app.models import AppStatus, JobStatus
from tests.conftest import FIXTURE_PROFILE
from app.profile import load_profile


@pytest.fixture
def me():
    p = load_profile(FIXTURE_PROFILE).model_copy(deep=True)
    p.identity.city = "Hyderabad"
    return p


@pytest.mark.parametrize(("text", "location", "locked"), [
    ("Candidates must be currently located in Bangalore. Remote work is not available.", "Bangalore, India", True),
    ("This internship is only open to students residing in Mumbai.", "Mumbai", True),
    ("Candidates from Hyderabad are not eligible for this role.", "Bangalore", True),
    ("Local candidates only.", "Chennai, India", True),
    ("Applicants must currently reside in the United States.", "New York, NY", True),
    ("Local candidates only.", "Hyderabad, Telangana", False),        # that's you
    ("Must be based in Hyderabad.", "Hyderabad", False),
    ("Candidates should be living in Bangalore or willing to relocate.", "Bangalore", False),  # you'll relocate
    ("You must be located in India.", "Remote, India", False),
    ("Must be located in a quiet place with a reliable internet connection.", "Remote", False),
    ("We are a team based in Bangalore building AI agents.", "Bangalore", False),
])
def test_postings_only_for_people_living_elsewhere(me, text, location, locked):
    assert bool(filters.location_locked(text, location, me)) is locked


def _client(routes: dict[str, int]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        for part, code in routes.items():
            if part in str(request.url):
                return httpx.Response(code, json={"jobPostingInfo": {}} if code == 200 else {})
        return httpx.Response(500)
    c = httpx.Client(transport=httpx.MockTransport(handler))
    c._test_transport = True
    return c


def test_sweep_withdraws_closed_and_location_locked_jobs(session, me):
    def add(ext, desc="", source="greenhouse", status=AppStatus.QUEUED):
        job, _ = tracker.upsert_job(session, source=source, external_id=ext, url=f"https://x/{ext}", company="Acme",
                                    title="SWE Intern", location="Bangalore, India", description=desc,
                                    role_family="software_engineer", status=JobStatus.MATCHED, priority=0.5)
        job.last_seen_at = None
        app = tracker.create_application(session, job, me)
        if status != AppStatus.QUEUED:
            tracker.set_status(session, app, status)
        return app
    open_, closed = add("acme:1"), add("acme:2")
    paused_closed = add("acme:3", status=AppStatus.NEEDS_INPUT)
    local = add("acme:4", "Candidates must be currently located in Bangalore.")
    session.commit()
    c = _client({"/jobs/1": 200, "/jobs/2": 404, "/jobs/3": 404})
    out = openness.sweep(session, me, client=c, pause=0)
    assert out == {"checked": 3, "closed": 2, "location": 1, "unknown": 0}
    assert open_.status == AppStatus.QUEUED and open_.job.last_seen_at is not None
    assert closed.status == paused_closed.status == local.status == AppStatus.WITHDRAWN
    assert closed.job.skip_reason.startswith("Applications closed")
    assert "Bangalore" in local.job.skip_reason


def test_workday_taken_down_answer_counts_as_closed():
    from app.models import Job

    def handler(request):
        return httpx.Response(403, json={"errorCode": "S22", "message": "permission denied"})
    c = httpx.Client(transport=httpx.MockTransport(handler))
    c._test_transport = True
    job = Job(source="workday", external_id="cisco:2029326-1",
              url="https://cisco.wd5.myworkdayjobs.com/en-US/Cisco_Careers/job/Software-Engineer_2029326-1")
    assert openness.check(job, c) is False


def test_a_busy_site_is_left_for_later(session, me):
    job, _ = tracker.upsert_job(session, source="greenhouse", external_id="acme:9", url="https://x/9", company="Acme",
                                title="SWE Intern", location="Bangalore", role_family="software_engineer",
                                status=JobStatus.MATCHED)
    job.last_seen_at = None
    app = tracker.create_application(session, job, me)
    session.commit()
    out = openness.sweep(session, me, client=_client({"/jobs/9": 429}), pause=0)
    assert app.status == AppStatus.QUEUED and out["closed"] == 0
