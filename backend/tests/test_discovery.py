from __future__ import annotations

import threading

from sqlalchemy import select

import app.scheduler as scheduler_mod
from app.companies import CompanyBoard
from app.db import init_db, make_engine, make_session_factory
from app.discovery import run_discovery
from app.matcher import MatchResult
from app.models import AppStatus, Application, DiscoveryRun, Job, JobStatus, SubmitMode
from tests.test_sources import client_for

GH_JOBS = {"jobs": [
    {"id": 1, "title": "Machine Learning Intern", "absolute_url": "https://gh/1", "location": {"name": "Hyderabad, India"},
     "content": "Build models with PyTorch. Stipend ₹25,000 per month."},
    {"id": 2, "title": "Senior Backend Engineer", "absolute_url": "https://gh/2", "location": {"name": "Pune"},
     "content": "8+ years of experience."},
    {"id": 3, "title": "Software Engineer", "absolute_url": "https://gh/3", "location": {"name": "Bengaluru"},
     "content": "You have 5+ years of experience in Go."},
    {"id": 4, "title": "Software Engineer, New Grad", "absolute_url": "https://gh/4", "location": {"name": "Pune, India"},
     "content": "Java, algorithms."},
    {"id": 5, "title": "Account Executive", "absolute_url": "https://gh/5", "location": {"name": "Mumbai"}, "content": ""},
    {"id": 6, "title": "AI Engineer Intern", "absolute_url": "https://gh/6", "location": {"name": "London, UK"},
     "content": "We are unable to sponsor visas."},
    {"id": 7, "title": "Data Intern", "absolute_url": "https://gh/7", "location": {"name": "Hyderabad"},
     "content": "SQL dashboards."},
]}


class FakeMatcher:
    name = "fake"
    requests_made = 0

    def match(self, jobs):
        out = []
        for j in jobs:
            if "Machine Learning" in j.title:
                out.append(MatchResult(j.ref, "ai_ml_engineer", 0.9, "Strong ML fit"))
            elif "New Grad" in j.title:
                out.append(MatchResult(j.ref, "software_engineer", 0.7, "Decent fit"))
            else:
                out.append(MatchResult(j.ref, "software_engineer", 0.3, "Weak"))
        return out


def _factory(settings):
    engine = make_engine(settings.database_url)
    init_db(engine)
    return make_session_factory(engine)


def test_full_run_filters_matches_and_queues(settings):
    factory = _factory(settings)
    client = client_for({"GET /v1/boards/acme/jobs": GH_JOBS, "GET /v1/boards/broken/jobs": (500, {})})
    boards = [CompanyBoard("Acme", "greenhouse", "acme"), CompanyBoard("Broken", "greenhouse", "broken")]
    run_id = run_discovery(factory, settings, matcher=FakeMatcher(), client=client, boards=boards)

    with factory() as s:
        run = s.get(DiscoveryRun, run_id)
        assert run.status == "done" and run.jobs_seen == 7 and run.jobs_new == 7
        assert run.companies_checked == 1 and any("Broken" in e for e in run.errors)  # one bad board doesn't stop the run
        jobs = {j.external_id: j for j in s.scalars(select(Job))}
        assert jobs["acme:2"].skip_reason == "Senior / experienced role"
        assert jobs["acme:3"].skip_reason == "Needs 5+ years of experience"
        assert jobs["acme:5"].skip_reason.startswith("Role type you never apply to")
        assert jobs["acme:6"].skip_reason == "Abroad and the posting can't sponsor a visa"
        assert jobs["acme:7"].skip_reason == "Weak match (30%)"
        assert jobs["acme:2"].description is None  # skipped jobs don't keep descriptions
        assert jobs["acme:1"].status == JobStatus.APPLIED and jobs["acme:4"].status == JobStatus.APPLIED
        assert jobs["acme:1"].priority > jobs["acme:4"].priority  # better score + Hyderabad (#1 location)
        apps = s.scalars(select(Application)).all()
        assert len(apps) == 2 and run.apps_queued == 2
        assert all(a.status == AppStatus.QUEUED and a.submit_mode == SubmitMode.MANUAL for a in apps)
        assert {a.resume_file for a in apps} == {"resumes/ai-ml-engineer.pdf", "resumes/software-engineer.pdf"}

    # second run: nothing is new, nothing is re-evaluated or re-queued
    run2 = run_discovery(factory, settings, matcher=FakeMatcher(), client=client, boards=boards[:1])
    with factory() as s:
        r2 = s.get(DiscoveryRun, run2)
        assert (r2.jobs_seen, r2.jobs_new, r2.apps_queued) == (7, 0, 0)
        assert len(s.scalars(select(Job)).all()) == 7


def test_auto_queue_limit_leaves_backlog(settings):
    factory = _factory(settings)
    many = {"jobs": [{"id": i, "title": f"Machine Learning Intern, Team {i}", "absolute_url": f"https://gh/{i}",
                      "location": {"name": "Hyderabad"}, "content": "PyTorch"} for i in range(5)]}
    client = client_for({"GET /v1/boards/acme/jobs": many})
    run_id = run_discovery(factory, settings, matcher=FakeMatcher(), client=client,
                           boards=[CompanyBoard("Acme", "greenhouse", "acme")])
    with factory() as s:
        assert s.get(DiscoveryRun, run_id).apps_queued == 2  # fixture's auto_queue_per_run
        assert len(s.scalars(select(Job).where(Job.status == JobStatus.MATCHED)).all()) == 3


def test_failed_matcher_keeps_jobs_for_next_run(settings):
    class Broken:
        name = "broken"

        def match(self, jobs):
            raise RuntimeError("boom")

    factory = _factory(settings)
    client = client_for({"GET /v1/boards/acme/jobs": GH_JOBS})
    run_id = run_discovery(factory, settings, matcher=Broken(), client=client,
                           boards=[CompanyBoard("Acme", "greenhouse", "acme")])
    with factory() as s:
        run = s.get(DiscoveryRun, run_id)
        assert run.status == "done" and any("boom" in e for e in run.errors)
        assert len(s.scalars(select(Job).where(Job.status == JobStatus.NEW)).all()) == 3


def test_api_discovery_endpoints(client, monkeypatch):
    gate = threading.Event()
    started = threading.Event()

    def fake_run(factory, settings, *, run_id, trigger):  # noqa: ARG001
        started.set()
        gate.wait(5)
        with factory() as s:
            r = s.get(DiscoveryRun, run_id)
            r.status = "done"
            s.commit()
        return run_id

    monkeypatch.setattr(scheduler_mod, "run_discovery", fake_run)
    r = client.post("/api/discovery/run")
    assert r.status_code == 202
    started.wait(5)
    assert client.post("/api/discovery/run").status_code == 409  # one run at a time
    st = client.get("/api/discovery/status").json()
    assert st["running"] is True and st["ai_configured"] is False
    gate.set()
    for _ in range(50):
        if not client.get("/api/discovery/status").json()["running"]:
            break
        threading.Event().wait(0.05)
    st = client.get("/api/discovery/status").json()
    assert st["running"] is False and st["last"]["status"] == "done"
    assert len(client.get("/api/discovery/runs").json()) == 1


def test_api_jobs_queue_and_skip(client):
    from app import tracker

    s = client.app_state.session_factory()
    j1, _ = tracker.upsert_job(s, source="greenhouse", external_id="a", url="https://x/a", company="NVIDIA",
                               title="ML Intern", role_family="ai_ml_engineer", match_score=0.8, priority=0.9,
                               status=JobStatus.MATCHED)
    j2, _ = tracker.upsert_job(s, source="lever", external_id="b", url="https://x/b", company="Acme",
                               title="SWE Intern", role_family="software_engineer", match_score=0.6, priority=0.5,
                               status=JobStatus.MATCHED)
    j3, _ = tracker.upsert_job(s, source="lever", external_id="c", url="https://x/c", company="Acme",
                               title="Sales", status=JobStatus.SKIPPED, skip_reason="Role type you never apply to (sales)")
    s.commit()
    ids = (j1.id, j2.id, j3.id)
    s.close()
    page = client.get("/api/jobs").json()
    assert [j["company"] for j in page["items"]] == ["NVIDIA", "Acme"] and page["items"][0]["is_dream"]
    assert page["counts"]["skipped"] == 1
    app = client.post(f"/api/jobs/{ids[0]}/queue").json()
    assert app["submit_mode"] == "manual" and app["is_dream"]  # you always submit
    assert client.get("/api/jobs", params={"status": "applied"}).json()["items"][0]["application_id"] == app["id"]
    assert client.post(f"/api/jobs/{ids[0]}/skip").status_code == 409
    assert client.post(f"/api/jobs/{ids[1]}/skip").json()["skip_reason"] == "Skipped by you"
    assert client.post(f"/api/jobs/{ids[2]}/queue").status_code == 409  # no role family
    assert client.get(f"/api/jobs/{ids[0]}").json()["title"] == "ML Intern"


def test_role_key_groups_same_role_across_cities():
    from app.discovery import role_key

    a = role_key("Databricks", "Software Engineering Intern (2027 Start) - Aarhus")
    b = role_key("Databricks", "Software Engineering Intern (2027)")
    c = role_key("Databricks", "Software Engineering Intern 2027 (Zurich)")
    assert a == b == c
    assert role_key("Databricks", "Software Engineer - New Grad (2027 Start) - London") != a
    assert role_key("Pinterest", "Software Engineering Intern (2027)") != a


def test_same_role_in_many_cities_is_queued_once(settings):
    factory = _factory(settings)
    cities = ["Hyderabad", "Pune", "Bengaluru"]
    jobs = {"jobs": [{"id": i, "title": f"Machine Learning Intern (2027) - {c}", "absolute_url": f"https://gh/{i}",
                      "location": {"name": f"{c}, India"}, "content": "PyTorch"} for i, c in enumerate(cities)]}
    client = client_for({"GET /v1/boards/acme/jobs": jobs})
    run_discovery(factory, settings, matcher=FakeMatcher(), client=client, boards=[CompanyBoard("Acme", "greenhouse", "acme")])
    with factory() as s:
        apps = s.scalars(select(Application)).all()
        assert len(apps) == 1 and apps[0].job.location == "Hyderabad, India"  # best location wins
        dup = s.scalars(select(Job).where(Job.status == JobStatus.SKIPPED)).all()
        assert len(dup) == 2 and all("already queued" in j.skip_reason for j in dup)


def test_india_tier_always_beats_abroad(profile):
    from app import filters
    from app.discovery import job_priority

    india_weak = job_priority(0.56, filters.check_location("Kochi, India", False, profile), profile, "Acme")
    abroad_perfect = job_priority(1.0, filters.check_location("Zurich, CH", False, profile), profile, "Acme")
    abroad_dream = job_priority(1.0, filters.check_location("Santa Clara, CA", False, profile), profile, "NVIDIA")
    hyd = job_priority(0.7, filters.check_location("Hyderabad", False, profile), profile, "Acme")
    blr = job_priority(0.7, filters.check_location("Bengaluru", False, profile), profile, "Acme")
    assert india_weak > abroad_perfect and india_weak > abroad_dream
    assert hyd > blr  # your city ranking still applies inside the India tier


def _focused(profile):
    t = profile.targeting.model_copy(update={"focus_families": ["ai_ml_engineer"], "focus_locations": ["Hyderabad"],
                                             "other_roles_share": 0.25})
    return profile.model_copy(update={"targeting": t})


def test_focus_roles_and_city_jump_ahead(profile):
    from app import filters
    from app.discovery import job_priority

    p = _focused(profile)
    loc = lambda s: filters.check_location(s, False, p)  # noqa: E731
    ai_hyd = job_priority(0.6, loc("Hyderabad"), p, "Acme", "ai_ml_engineer")
    ai_blr = job_priority(0.6, loc("Bengaluru"), p, "Acme", "ai_ml_engineer")
    sde_hyd = job_priority(1.0, loc("Hyderabad"), p, "Acme", "software_engineer")
    sde_blr = job_priority(1.0, loc("Bengaluru"), p, "Acme", "software_engineer")
    ai_abroad = job_priority(1.0, loc("Zurich, CH"), p, "Acme", "ai_ml_engineer")
    assert ai_hyd > ai_blr > sde_hyd > sde_blr  # AI anywhere in India beats other roles, even perfect ones
    assert sde_blr > ai_abroad                   # India first still holds
    assert sde_hyd > sde_blr                     # Hyderabad gets a real boost


def test_queue_caps_other_roles(settings, session, profile):
    from app import tracker
    from app.discovery import _Ctx, queue_best
    from app.models import DiscoveryRun

    p = _focused(profile)
    p = p.model_copy(update={"settings": p.settings.model_copy(update={"auto_queue_per_run": 4})})
    for i in range(6):
        fam = "software_engineer" if i < 4 else "ai_ml_engineer"
        job, _ = tracker.upsert_job(session, source="greenhouse", external_id=f"q{i}", url=f"https://e.com/q{i}",
                                    company=f"Co{i}", title=f"Role {i}", role_family=fam, location="Hyderabad")
        job.status, job.match_score = JobStatus.MATCHED, 0.9
    run = DiscoveryRun(trigger="test", status="running", errors=[])
    session.add(run)
    session.commit()
    queue_best(_Ctx(session, run, p, None))
    fams = [a.job.role_family for a in session.scalars(select(Application))]
    assert fams.count("ai_ml_engineer") == 2 and fams.count("software_engineer") == 1  # 25% of 4 = 1 other role


def test_company_career_sites_beat_job_boards(profile):
    from app import filters
    from app.discovery import job_priority

    p = _focused(profile)
    blr, hyd = filters.check_location("Bengaluru", False, p), filters.check_location("Hyderabad", False, p)
    site_blr = job_priority(0.7, blr, p, "Acme", "ai_ml_engineer", "greenhouse")
    board_hyd = job_priority(0.9, hyd, p, "Acme", "ai_ml_engineer", "internshala")
    wellfound_hyd = job_priority(0.7, hyd, p, "Acme", "ai_ml_engineer", "wellfound")
    other_site = job_priority(1.0, hyd, p, "Acme", "software_engineer", "greenhouse")
    assert site_blr > board_hyd            # a company's own career page beats a job board, even in Hyderabad
    assert wellfound_hyd > board_hyd       # Wellfound over Internshala
    assert site_blr > other_site           # AI roles still come before other roles
