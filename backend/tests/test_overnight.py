"""Overnight filling: once a day, in a window after the set time, only when something is queued. Never submits."""

from __future__ import annotations

from datetime import date, datetime, time
from pathlib import Path

import pytest

from app import tracker
from app.apply.schedule import OvernightFill, due, next_run, parse_time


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
