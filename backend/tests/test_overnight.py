"""Overnight filling: once a day, in a window after the set time, only when something is queued. Never submits."""

from __future__ import annotations

from datetime import date, datetime, time
from pathlib import Path

import pytest

from app import tracker
from app.apply.schedule import OvernightFill, due, lid_closed_and_asleep, next_run, parse_time


@pytest.mark.parametrize(("raw", "want"), [("05:00", time(5)), ("5:30", time(5, 30)), (300, time(5)),
                                           ("off", None), (None, None), ("", None)])
def test_parse_time(raw, want):
    assert parse_time(raw) == want


def test_due_once_a_day_inside_the_window():
    at = time(5)
    assert not due(datetime(2026, 11, 27, 4, 59), at, None)
    assert due(datetime(2026, 11, 27, 5, 0), at, None)
    assert due(datetime(2026, 11, 27, 7, 30), at, None)           # Mac woke a bit late: still fine
    assert not due(datetime(2026, 11, 27, 8, 0), at, None)        # too late: no Chrome popping up mid-day
    assert not due(datetime(2026, 11, 27, 5, 30), at, date(2026, 11, 27))  # already ran today
    assert not due(datetime(2026, 11, 27, 5, 30), None, None)     # turned off


def test_next_run():
    at = time(5)
    assert next_run(datetime(2026, 11, 26, 22, 0), at, None) == datetime(2026, 11, 27, 5, 0)
    assert next_run(datetime(2026, 11, 27, 6, 0), at, date(2026, 11, 27)) == datetime(2026, 11, 28, 5, 0)
    assert next_run(datetime(2026, 11, 27, 6, 0), at, None) == datetime(2026, 11, 27, 6, 0)  # due now
    assert next_run(datetime(2026, 11, 27, 6, 0), None, None) is None


class FakeRunner:
    def __init__(self, busy=False):
        self.running_id = 9 if busy else None
        self.started = 0

    def start(self, app_ids=None):
        self.started += 1
        return 1


def _queue(session, profile):
    job, _ = tracker.upsert_job(session, source="greenhouse", external_id="o1", url="https://e.com/o1",
                                company="Acme", title="AI Intern", role_family="ai_ml_engineer")
    tracker.create_application(session, job, profile)
    session.commit()


def _sched(settings, session, runner):
    from sqlalchemy.orm import sessionmaker
    o = OvernightFill(sessionmaker(bind=session.get_bind(), expire_on_commit=False), settings, runner)
    o.fill_at = lambda: time(5)
    o.asleep = lambda: False
    return o


def test_tick_starts_once_when_queued(settings, session, profile):
    _queue(session, profile)
    runner = FakeRunner()
    o = _sched(settings, session, runner)
    assert o.tick(datetime(2026, 11, 27, 4, 0)) is None
    assert o.tick(datetime(2026, 11, 27, 5, 1)) == 1
    assert o.tick(datetime(2026, 11, 27, 5, 2)) is None
    assert runner.started == 1
    assert o.tick(datetime(2026, 11, 28, 5, 1)) == 1


def test_tick_skips_empty_queue_and_waits_for_open_window(settings, session, profile):
    runner = FakeRunner()
    o = _sched(settings, session, runner)
    assert o.tick(datetime(2026, 11, 27, 5, 1)) is None and runner.started == 0   # nothing queued
    _queue(session, profile)
    busy = FakeRunner(busy=True)
    o2 = _sched(settings, session, busy)
    assert o2.tick(datetime(2026, 11, 28, 5, 1)) is None and busy.started == 0     # Chrome still open
    busy.running_id = None
    assert o2.tick(datetime(2026, 11, 28, 5, 3)) == 1                              # retried a minute later


def test_overnight_fill_only_uses_the_fill_runner():
    src = (Path(__file__).parents[1] / "app" / "apply" / "schedule.py").read_text()
    assert ".click(" not in src and "submit(" not in src.lower()


def test_apply_status_shows_next_overnight_run(client):
    st = client.get("/api/apply/status").json()
    assert st["overnight_at"] is None or len(st["overnight_at"]) == 5
    assert "overnight_next" in st


LID = """  |   "AppleClamshellCausesSleep" = {causes}
  |   "AppleClamshellState" = {closed}
"""


def test_lid_closed_and_asleep():
    assert lid_closed_and_asleep(LID.format(causes="Yes", closed="Yes"))
    assert not lid_closed_and_asleep(LID.format(causes="Yes", closed="No"))   # lid open
    assert not lid_closed_and_asleep(LID.format(causes="No", closed="Yes"))   # lid closed on an external display
    assert not lid_closed_and_asleep("")                                      # can't tell: assume awake


def test_tick_waits_while_the_lid_is_closed(settings, session, profile):
    """A brief 'dark wake' with the lid closed must not start a run: it would freeze when the Mac sleeps again."""
    _queue(session, profile)
    runner = FakeRunner()
    o = _sched(settings, session, runner)
    o.asleep = lambda: True
    assert o.tick(datetime(2026, 11, 27, 5, 1)) is None and runner.started == 0
    o.asleep = lambda: False                                                  # you open the lid at 6:30
    assert o.tick(datetime(2026, 11, 27, 6, 30)) == 1                         # the day wasn't used up


# ----------------------------------------------------------------------------- frozen Chrome

class FrozenPage:
    def __init__(self, killed):
        self.killed, self.closed = killed, False

    def goto(self, *a, **k):
        if not self.killed.wait(10):          # hangs like Chrome after the Mac slept, until it's force-quit
            raise AssertionError("watchdog never fired")
        raise RuntimeError("Target page, context or browser has been closed")

    def is_closed(self):
        return self.closed

    def close(self):
        self.closed = True


class FrozenBrowser:
    def __init__(self):
        import threading
        self.killed = threading.Event()

    def new_page(self):
        return FrozenPage(self.killed)


def test_frozen_chrome_is_closed_and_forms_stay_lined_up(settings, session, profile):
    from sqlalchemy.orm import sessionmaker

    from app.apply.runner import run_apply
    from app.models import Application, ApplyRun, AppStatus

    for n, company in enumerate(["Acme", "Beta"], 1):
        job, _ = tracker.upsert_job(session, source="greenhouse", external_id=f"{company.lower()}:{n}",
                                    url=f"https://job-boards.greenhouse.io/{company.lower()}/jobs/{n}",
                                    company=company, title="ML Intern", role_family="ai_ml_engineer")
        tracker.create_application(session, job, profile)
    session.commit()
    br = FrozenBrowser()
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    run_id = run_apply(factory, settings, browser=br, stall_seconds=0.3, kill=br.killed.set)
    assert br.killed.is_set()
    with factory() as s:
        apps = s.query(Application).all()
        assert {a.status for a in apps} == {AppStatus.QUEUED}         # nothing marked failed
        assert all((a.attempts or 0) == 0 for a in apps)              # the freeze doesn't count as an attempt
        run = s.get(ApplyRun, run_id)
        assert run.status == "done" and run.processed == 0
        assert any("stopped responding" in e for e in run.errors)


def test_kill_browser_only_touches_the_apps_chrome(tmp_path, monkeypatch):
    import os

    from app.apply.browser import kill_browser

    killed = []
    monkeypatch.setattr(os, "kill", lambda pid, sig: killed.append(pid))
    prof = tmp_path / "browser-profile"
    ps = (f" 101 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --user-data-dir={prof} about:blank\n"
          f" 102 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome\n"            # your own Chrome
          f" 103 Google Chrome Helper --type=renderer --user-data-dir={prof}\n")
    assert kill_browser(prof, ps) == [101, 103] and killed == [101, 103]
