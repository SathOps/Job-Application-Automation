"""Applying as soon as a job is found (settings.apply_as_found): quick searches, instant fills, one open window."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
import yaml
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app import tracker
from app.apply import runner as runner_mod
from app.apply.schedule import RETRY_AFTER, InstantFill
from app.companies import CompanyBoard
from app.discovery import QUICK, run_discovery
from app.models import AppStatus, Application, ApplyRun, DiscoveryRun, Job, utcnow
from app.scheduler import DiscoveryRunner
from tests.test_discovery import FakeMatcher, _factory
from tests.test_overnight import FakeRunner
from tests.test_sources import client_for


@pytest.fixture(autouse=True)
def _own_profile(settings, tmp_path):
    """A copy: these tests change settings, and the shared test profile must stay as it is."""
    mine = tmp_path / "profile.yaml"
    mine.write_text(settings.profile_path.read_text())
    object.__setattr__(settings, "profile_path", mine)


def _turn_on(settings, **more):
    d = yaml.safe_load(settings.profile_path.read_text())
    d["settings"].update({"apply_as_found": True, **more})
    settings.profile_path.write_text(yaml.safe_dump(d, allow_unicode=True))


def _queue(s, profile, n, source="greenhouse"):
    job, _ = tracker.upsert_job(s, source=source, external_id=f"co{n}:{n}", url=f"https://e.com/{source}/{n}",
                                company=f"Company {n}", title="AI Intern", role_family="ai_ml_engineer")
    app = tracker.create_application(s, job, profile)
    s.commit()
    return app.id


def _instant(settings, session, runner):
    f = InstantFill(sessionmaker(bind=session.get_bind(), expire_on_commit=False), settings, runner)
    f.asleep = lambda: False
    return f


def test_a_new_job_starts_a_fill_at_any_hour(settings, session, profile):
    _queue(session, profile, 1)
    runner = FakeRunner()
    f = _instant(settings, session, runner)
    now = datetime(2026, 12, 19, 14, 30)
    assert f.tick(now) is None                                     # off unless you turn it on
    _turn_on(settings)
    f.asleep = lambda: True
    assert f.tick(now) is None                                     # lid closed: wait
    f.asleep = lambda: False
    assert f.tick(now) == 1
    assert f.tick(now + timedelta(minutes=1)) is None              # the same job isn't tried every minute
    _queue(session, profile, 2)
    assert f.tick(now + timedelta(minutes=2)) == 1                 # a new one is
    assert f.tick(now + timedelta(minutes=2) + RETRY_AFTER) == 1   # one that didn't work: again after an hour
    runner.running_id = 5
    _queue(session, profile, 3)
    assert f.tick(now + timedelta(hours=5)) is None                # the open window picks it up itself


def test_sites_the_app_cant_open_never_start_a_fill(settings, session, profile):
    _turn_on(settings)
    for n, src in enumerate(("lever", "keka", "linkedin"), 1):
        _queue(session, profile, n, src)
    runner = FakeRunner()
    assert _instant(settings, session, runner).tick() is None and runner.started == 0


def _many(n):
    return {"jobs": [{"id": i, "title": f"Machine Learning Intern, Team {i}", "absolute_url": f"https://gh/{i}",
                      "location": {"name": "Hyderabad"}, "content": "PyTorch"} for i in range(n)]}


@pytest.mark.parametrize("trigger", [QUICK, "manual"])
def test_jobs_it_can_apply_to_come_first(settings, trigger):
    _turn_on(settings, auto_apply_per_run=4)
    factory = _factory(settings)
    lever = [{"id": "x1", "text": "Machine Learning Intern", "hostedUrl": "https://jobs.lever.co/beta/x1",
              "categories": {"location": "Pune"}, "descriptionPlain": "PyTorch"}]
    c = client_for({"GET /v1/boards/acme/jobs": _many(6), "GET /v0/postings/beta": lever})
    boards = [CompanyBoard("Beta", "lever", "beta"), CompanyBoard("Acme", "greenhouse", "acme")]
    with factory() as s:
        run = DiscoveryRun(trigger=trigger, status="running", errors=[])
        s.add(run)
        s.commit()
        rid = run.id
    run_discovery(factory, settings, run_id=rid, trigger=trigger, matcher=FakeMatcher(), client=c, boards=boards)
    asked = [x for x in c.calls if x.startswith("GET /v")]
    assert asked[0] == "GET /v1/boards/acme/jobs"                                # applied to by the app: checked first
    assert ("GET /v0/postings/beta" in asked) == (trigger == "manual")          # quick searches check nothing else
    with factory() as s:
        by = [a.job.source for a in s.scalars(select(Application))]
        assert by.count("greenhouse") >= 4 and (trigger != QUICK or by == ["greenhouse"] * 4)


def test_quick_search_runs_between_full_ones(settings):
    factory = _factory(settings)
    d = DiscoveryRunner(factory, settings)
    assert not d.quick_due()                                       # off by default
    _turn_on(settings, quick_search_minutes=60)
    with factory() as s:
        s.add(DiscoveryRun(trigger="manual", status="done", errors=[], started_at=utcnow() - timedelta(minutes=30)))
        s.commit()
    assert not d.quick_due()
    with factory() as s:
        s.scalars(select(DiscoveryRun)).one().started_at = utcnow() - timedelta(minutes=61)
        s.commit()
    before = d.next_run_at()
    assert d.quick_due()
    with factory() as s:
        s.add(DiscoveryRun(trigger=QUICK, status="done", errors=[], started_at=utcnow()))
        s.commit()
    assert not d.quick_due() and d.next_run_at() == before         # a quick one doesn't push the full search back


class Tab:
    closed = False
    url = "https://e.com/form"

    def is_closed(self):
        return self.closed

    def inner_text(self, *_, **__):
        return "Your form"


def test_jobs_found_while_the_window_is_open_join_it(settings, session, profile, monkeypatch):
    _turn_on(settings)
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    first, tabs, order = _queue(session, profile, 1), [], []

    def fill(ctx, browser, app):  # noqa: ANN001, ARG001
        order.append(app.id)
        tracker.set_status(ctx.session, app, AppStatus.READY_TO_SUBMIT, "Filled")
        ctx.session.commit()
        tabs.append(Tab())
        if len(order) == 1:                                        # a search queues another one meanwhile
            with factory() as s:
                s.add(Job(source="greenhouse", external_id="late:1", url="https://e.com/late", company="Late", title="ML Intern",
                          role_family="ai_ml_engineer", status="matched"))
                s.flush()
                tracker.create_application(s, s.scalars(select(Job).where(Job.company == "Late")).one(), profile)
                s.commit()
        else:
            for t in tabs:
                t.closed = True
        return runner_mod.Outcome.FILLED, tabs[-1]

    monkeypatch.setattr(runner_mod, "process_application", fill)
    monkeypatch.setattr(runner_mod, "MORE_SECONDS", 0)
    monkeypatch.setattr("app.openness.sweep", lambda *a, **k: 0)
    monkeypatch.setattr("app.notify.notify", lambda *a, **k: True)
    rid = runner_mod.run_apply(factory, settings, browser=object())
    with factory() as s:
        assert len(order) == 2 and order[0] == first
        assert s.get(ApplyRun, rid).processed == 2


def test_closing_the_window_keeps_forms_lined_up(settings, session, profile):
    ids = [_queue(session, profile, 1), _queue(session, profile, 2)]

    class Closed:
        def new_page(self):
            raise RuntimeError("Target page, context or browser has been closed")

    class Opens(Closed):
        def new_page(self):
            class P(Tab):
                def goto(self, *a, **k):
                    raise RuntimeError("Page.goto: Target page, context or browser has been closed")

                def close(self):
                    self.closed = True
            return P()

    with session.no_autoflush:
        for a in session.scalars(select(Application)):
            a.job.external_id = f"acme:{a.id}"
    session.commit()
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    runner_mod.run_apply(factory, settings, browser=Opens())
    with factory() as s:
        apps = s.scalars(select(Application).where(Application.id.in_(ids))).all()
        assert {(a.status, a.attempts or 0) for a in apps} == {(AppStatus.QUEUED, 0)}
