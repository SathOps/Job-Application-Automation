from __future__ import annotations

from app import tracker
from app.models import Application, AppStatus
from app.profile import load_profile
from tests.conftest import FIXTURE_PROFILE


def _seed(client):
    profile = load_profile(FIXTURE_PROFILE)
    s = client.app_state.session_factory()
    jobs = [
        ("greenhouse", "Acme", "ai_ml_engineer"),
        ("linkedin", "Papaya", "software_engineer"),
        ("lever", "Google", "ai_ml_engineer"),
        ("lever", "Orbit", "software_engineer"),
    ]
    apps = []
    for i, (src, company, fam) in enumerate(jobs):
        job, _ = tracker.upsert_job(s, source=src, external_id=str(i), url=f"https://e.com/{i}",
                                    company=company, title=f"Role {i}", location="Hyderabad", role_family=fam)
        apps.append(tracker.create_application(s, job, profile))
    tracker.set_status(s, apps[0], AppStatus.SUBMITTED)
    tracker.set_status(s, apps[0], AppStatus.INTERVIEW)
    tracker.set_status(s, apps[1], AppStatus.READY_TO_SUBMIT)
    tracker.set_status(s, apps[2], AppStatus.NEEDS_REVIEW)
    tracker.set_status(s, apps[3], AppStatus.NEEDS_INPUT)
    tracker.record_question(s, "Expected stipend?", application=apps[3])
    s.commit()
    ids = [a.id for a in apps]
    s.close()
    return ids


def test_stats(client):
    _seed(client)
    body = client.get("/api/stats?days=7").json()
    assert body["total_applications"] == 4
    assert body["needs_you"] == 3
    assert body["pending_questions"] == 1
    assert body["submitted_total"] == 1 and body["interviews"] == 1
    assert body["response_rate"] == 1.0
    assert len(body["per_day"]) == 7 and body["per_day"][-1]["count"] == 1
    assert [f["key"] for f in body["by_family"]] == ["ai_ml_engineer", "software_engineer"]


def test_applied_per_day_uses_your_days(client, monkeypatch):
    """One sent at 00:03 in India is still the day before in UTC, and was drawn on yesterday's bar (2026-12-23)."""
    import time
    from datetime import UTC, datetime, timedelta

    monkeypatch.setenv("TZ", "Asia/Kolkata")
    time.tzset()
    try:
        ids = _seed(client)
        s = client.app_state.session_factory()
        midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC).replace(tzinfo=None)
        s.get(Application, ids[0]).submitted_at = midnight + timedelta(seconds=1)
        s.get(Application, ids[1]).submitted_at = midnight - timedelta(seconds=1)
        s.commit()
        s.close()
        days = client.get("/api/stats?days=7").json()["per_day"]
        assert days[-1] == {"date": datetime.now().date().isoformat(), "count": 1} and days[-2]["count"] == 1
    finally:
        monkeypatch.undo()
        time.tzset()


def test_list_filter_and_search(client):
    _seed(client)
    assert client.get("/api/applications").json()["total"] == 4
    r = client.get("/api/applications", params={"status": ["needs_review", "ready_to_submit"]}).json()
    assert {a["job"]["company"] for a in r["items"]} == {"Google", "Papaya"}
    r = client.get("/api/applications", params={"q": "goo"}).json()
    assert r["total"] == 1 and r["items"][0]["is_dream"] is True
    r = client.get("/api/applications", params={"family": "software_engineer", "source": "linkedin"}).json()
    assert [a["job"]["company"] for a in r["items"]] == ["Papaya"]


def test_queue_and_detail(client):
    ids = _seed(client)
    queue = client.get("/api/queue").json()
    assert {a["status"] for a in queue} == {"ready_to_submit", "needs_review", "needs_input"}
    detail = client.get(f"/api/applications/{ids[3]}").json()
    assert detail["questions"][0]["text"] == "Expected stipend?"
    assert detail["events"][0]["kind"] == "created"
    assert client.get("/api/applications/9999").status_code == 404


def test_status_update_and_conflict(client):
    ids = _seed(client)
    r = client.patch(f"/api/applications/{ids[1]}/status", json={"status": "submitted"})
    assert r.status_code == 200 and r.json()["submitted_at"]
    r = client.patch(f"/api/applications/{ids[0]}/status", json={"status": "queued"})
    assert r.status_code == 409
    r = client.post(f"/api/applications/{ids[0]}/notes", json={"message": "Round 2 on Friday"})
    assert r.json()["events"][-1]["message"] == "Round 2 on Friday"


def test_answering_question_resumes_application(client):
    ids = _seed(client)
    pending = client.get("/api/questions").json()
    assert pending[0]["waiting_applications"] == 1 and pending[0]["companies"] == ["Orbit"]
    r = client.post(f"/api/questions/{pending[0]['id']}/answer", json={"answer": "₹15,000 per month"}).json()
    assert r["resumed_application_ids"] == [ids[3]]
    assert client.get("/api/questions").json() == []
    assert client.get("/api/questions?status=answered").json()[0]["answer"] == "₹15,000 per month"
    assert client.post("/api/questions/999/answer", json={"answer": "x"}).status_code == 404
    assert client.post(f"/api/questions/{pending[0]['id']}/answer", json={"answer": ""}).status_code == 422


def test_withdrawing_an_application_hides_its_questions(client):
    ids = _seed(client)
    assert len(client.get("/api/questions").json()) == 1
    assert client.get("/api/stats").json()["pending_questions"] == 1
    assert client.patch(f"/api/applications/{ids[3]}/status", json={"status": "withdrawn"}).status_code == 200
    assert client.get("/api/questions").json() == []
    assert client.get("/api/stats").json()["pending_questions"] == 0
    assert len(client.get("/api/questions?status=all").json()) == 1  # kept, just not asked


def test_profile_endpoints_hide_private_fields(client):
    summary = client.get("/api/profile/summary").json()
    assert summary["name"] == "Test Person"
    assert [r["present"] for r in summary["resumes"]] == [True, False]
    assert summary["readiness"][0]["level"] == "blocker"
    ai = client.get("/api/profile/ai-view").text
    assert "test@example.com" not in ai and "1 Test Street" not in ai


def test_skipping_a_question_withdraws_the_jobs_waiting_on_it(client):
    from app import tracker
    from app.models import AppStatus, Application, Job, JobStatus

    s = client.app_state.session_factory()
    job, _ = tracker.upsert_job(s, source="greenhouse", external_id="acme:9", url="https://e.com/9", company="Acme",
                                title="ML Intern", status=JobStatus.MATCHED)
    job.role_family = "ai_ml_engineer"
    from app.profile import load_profile
    from tests.conftest import FIXTURE_PROFILE
    app = tracker.create_application(s, job, load_profile(FIXTURE_PROFILE))
    q = tracker.record_question(s, "Describe your MS program", application=app)
    tracker.set_status(s, app, AppStatus.NEEDS_INPUT, "Paused")
    s.commit()
    qid, app_id = q.id, app.id
    s.close()
    r = client.post(f"/api/questions/{qid}/skip")
    assert r.status_code == 200 and r.json()["withdrawn_application_ids"] == [app_id]
    s = client.app_state.session_factory()
    assert s.get(Application, app_id).status == AppStatus.WITHDRAWN
    s.close()
