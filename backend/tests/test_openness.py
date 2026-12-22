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


def test_keka_companies_that_make_you_wait_are_left_out(client, monkeypatch):
    """2026-12-22: "Kindly observe our cooling-off period (minimum 87 days) before submitting another application"."""
    from datetime import timedelta

    from app.models import utcnow

    rules = {"threemonths": (4, 3.0), "oneday": (2, 1.0), "norule": None}

    def handler(request):
        company = request.url.host.split(".")[0]
        assert request.url.path == "/careers/duplicatedetectionsettings"
        if company == "broken":
            return httpx.Response(500)
        rule = rules[company]
        return httpx.Response(200, json={"coolingPeriodSettings": rule and {"coolingPeriod": {"unit": rule[0], "duration": rule[1]}}})
    c = httpx.Client(transport=httpx.MockTransport(handler))
    c._test_transport = True
    openness._KEKA_WAIT.clear()
    assert [openness.keka_wait_days(x, c) for x in ("threemonths", "oneday", "norule", "broken")] == [93, 1, 0, None]

    s, me_ = client.app_state.session_factory(), load_profile(FIXTURE_PROFILE)
    def add(company, n, sent_days_ago=None):
        job, _ = tracker.upsert_job(s, source="keka", external_id=f"{company}:{n}", url=f"https://x/{company}/{n}", company=company,
                                    title=f"AI Intern {n}", location="Pune, India", role_family="ai_ml_engineer",
                                    status=JobStatus.MATCHED, priority=0.9 - n / 100)
        app = tracker.create_application(s, job, me_)
        if sent_days_ago is not None:
            tracker.set_status(s, app, AppStatus.SUBMITTED, force=True)
            app.submitted_at = utcnow() - timedelta(days=sent_days_ago)
        return app.id
    for company in ("threemonths", "oneday", "norule", "broken"):
        add(company, 1, sent_days_ago=2)
    add("threemonths", 2)                                      # you'd have to wait: never suggested
    fine = [add(x, 2) for x in ("oneday", "norule", "broken")]
    best, other = add("fresh", 1), add("fresh", 2)             # one company, two jobs: the best match only
    s.commit()
    real = openness.keka_wait_days
    monkeypatch.setattr(openness, "keka_wait_days", lambda company, client=None: real(company, c))
    ask = lambda **kw: client.get("/api/assist/batch", params={"n": 10, "source": "keka", **kw}).json()  # noqa: E731
    got = ask()
    assert sorted(j["application_id"] for j in got["jobs"]) == sorted([*fine, best]) and got["waiting"] == 5
    assert best not in (ids := [j["application_id"] for j in ask(busy="fresh")["jobs"]]) and other not in ids
    s.expire_all()
    assert s.get(tracker.Application, other).status == AppStatus.QUEUED                       # kept for later
    s.close()


def test_connections_have_a_time_limit():
    """2026-12-22: a search and a Gmail check both hung for 18 hours after the Mac slept."""
    import inspect

    from app import matcher
    from app.mail import imap, markread

    assert "timeout=" in inspect.getsource(matcher.gemini_client)
    for m in (imap, markread):
        assert "IMAP4_SSL(GMAIL_IMAP, timeout=IMAP_TIMEOUT)" in inspect.getsource(m)


def test_a_silent_ai_server_is_given_up_on(session, monkeypatch):
    import socket

    from google import genai
    from google.genai import types

    from app import matcher
    from app.apply.answers import AnswerWriter, JobContext

    quiet = socket.socket()
    quiet.bind(("127.0.0.1", 0))
    quiet.listen(5)                                            # takes the connection, never answers
    url = f"http://127.0.0.1:{quiet.getsockname()[1]}"
    monkeypatch.setattr(matcher, "gemini_client", lambda key: genai.Client(
        api_key=key, http_options=types.HttpOptions(timeout=300, base_url=url)))
    w = AnswerWriter({}, session, api_key="x", model="m", daily_limit=10)
    job = JobContext("Acme", "Intern", "Pune", "", "internship", True)
    assert w.write("Why us?", job, None, long=True) is None    # left to you
    assert w.choose("Why us?", ["Pay", "Work"], job, multi=False) is None
    quiet.close()
