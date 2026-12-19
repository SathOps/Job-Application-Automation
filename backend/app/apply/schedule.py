"""When the app starts filling by itself: as soon as a job is found (InstantFill, at the end), or overnight.

Overnight filling: at a set time (5 AM by default) the app fills your queued forms in its Chrome window and
leaves them open, so they're ready when you wake up. Nothing is ever submitted: you press Submit in the morning.

It runs once a day, only within a few hours after the set time (so Chrome never pops up in the middle of your day
because the Mac woke late), only if something is queued, and never while a Chrome window from an earlier run is
still open. It also waits while the Mac is asleep with the lid closed: macOS wakes it for a few seconds now and then
("dark wake"), and a run started in one of those freezes when it falls back asleep.
"""

from __future__ import annotations

import logging
import re
import subprocess
import threading
from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.apply.platforms import APP_SOURCES
from app.config import Settings
from app.models import AppSetting, AppStatus, Application, Job
from app.profile import load_profile_with_raw

log = logging.getLogger(__name__)
WINDOW_HOURS = 3
RETRY_AFTER = timedelta(hours=1)
LAST_KEY = "overnight_fill_last"


def parse_time(value) -> time | None:  # noqa: ANN001
    """'05:00' / '5:30' / 'off' -> time or None."""
    if value in (None, "", False) or str(value).strip().lower() in ("off", "none", "no"):
        return None
    if isinstance(value, int):  # YAML reads 05:00 unquoted as minutes (300)
        return time(value // 60 % 24, value % 60)
    h, _, m = str(value).strip().partition(":")
    return time(int(h) % 24, int(m or 0))


def lid_closed_and_asleep(ioreg_output: str | None = None) -> bool:
    """True when the lid is closed and that puts the Mac to sleep (no external display keeping it awake)."""
    if ioreg_output is None:
        try:
            ioreg_output = subprocess.run(["ioreg", "-r", "-k", "AppleClamshellState", "-d", "4"], capture_output=True,
                                          text=True, timeout=10).stdout
        except Exception:  # noqa: BLE001  (not a Mac, or ioreg missing: assume awake)
            return False

    def flag(key: str) -> bool:
        m = re.search(rf'"{key}"\s*=\s*(Yes|No)', ioreg_output)
        return bool(m and m.group(1) == "Yes")

    return flag("AppleClamshellState") and flag("AppleClamshellCausesSleep")


def due(now: datetime, at: time | None, last_day: date | None, window_hours: float = WINDOW_HOURS) -> bool:
    """Whether a run should start now (local time). At most once per day, within the window after `at`."""
    if at is None:
        return False
    start = datetime.combine(now.date(), at)
    return start <= now < start + timedelta(hours=window_hours) and last_day != now.date()


def next_run(now: datetime, at: time | None, last_day: date | None) -> datetime | None:
    if at is None:
        return None
    today = datetime.combine(now.date(), at)
    if last_day != now.date() and now < today + timedelta(hours=WINDOW_HOURS):
        return max(today, now)
    return today + timedelta(days=1)


class InstantFill:
    """Applies as soon as a search queues something (settings.apply_as_found; asked for 2026-12-19): no set time.

    It looks once a minute. While a Chrome window from an earlier run is open, that run picks new jobs up itself.
    Forms that didn't work are tried again after an hour, not every minute."""

    def __init__(self, factory: sessionmaker[Session], settings: Settings, apply_runner):  # noqa: ANN001
        self.factory, self.settings, self.runner = factory, settings, apply_runner
        self._stop = threading.Event()
        self._tried: dict[int, datetime] = {}
        self.asleep = lid_closed_and_asleep

    def on(self) -> bool:
        try:
            return load_profile_with_raw(self.settings.profile_path)[0].settings.apply_as_found
        except Exception:  # noqa: BLE001
            return False

    def tick(self, now: datetime | None = None) -> int | None:
        now = now or datetime.now()
        if self.runner.running_id is not None or not self.on():
            return None
        with self.factory() as s:
            queued = set(s.scalars(select(Application.id).join(Application.job).where(
                Application.status == AppStatus.QUEUED, Job.source.in_(APP_SOURCES))))
        self._tried = {i: t for i, t in self._tried.items() if i in queued and now - t < RETRY_AFTER}
        if not queued - set(self._tried) or self.asleep():
            return None
        run_id = self.runner.start()
        if run_id is not None:
            self._tried.update(dict.fromkeys(queued, now))
            log.info("Applying to %s new job(s): run %s", len(queued), run_id)
        return run_id

    def start_schedule(self) -> None:
        def loop() -> None:
            self._stop.wait(45)
            while not self._stop.is_set():
                try:
                    self.tick()
                except Exception:  # noqa: BLE001
                    log.exception("Apply-as-found check failed")
                self._stop.wait(60)

        threading.Thread(target=loop, name="instant-fill", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()


class OvernightFill:
    def __init__(self, factory: sessionmaker[Session], settings: Settings, apply_runner):  # noqa: ANN001
        self.factory, self.settings, self.runner = factory, settings, apply_runner
        self._stop = threading.Event()
        self.asleep = lid_closed_and_asleep

    def fill_at(self) -> time | None:
        try:
            raw = load_profile_with_raw(self.settings.profile_path)[1]
            return parse_time((raw.get("settings") or {}).get("overnight_fill_at", "05:00"))
        except Exception:  # noqa: BLE001
            return None

    def last_day(self, s: Session) -> date | None:
        row = s.get(AppSetting, LAST_KEY)
        try:
            return date.fromisoformat(row.value) if row and row.value else None
        except ValueError:
            return None

    def next_run(self) -> datetime | None:
        with self.factory() as s:
            nxt = next_run(datetime.now(), self.fill_at(), self.last_day(s))
        return nxt.astimezone() if nxt else None  # with your Mac's timezone, so the dashboard shows it right

    def tick(self, now: datetime | None = None) -> int | None:
        """Start tonight's run if it's due. Returns the run id if one started."""
        now = now or datetime.now()
        with self.factory() as s:
            if not due(now, self.fill_at(), self.last_day(s)):
                return None
            queued = s.scalar(select(func.count()).select_from(Application).join(Application.job).where(
                Application.status == AppStatus.QUEUED, Job.source.in_(APP_SOURCES))) or 0
            if self.runner.running_id is not None:
                return None  # yesterday's Chrome window is still open: try again in a minute
            if queued and self.asleep():
                return None  # lid closed: wait for a real wake (still inside the window) instead of freezing
            row = s.get(AppSetting, LAST_KEY)  # mark the day as done even if nothing was queued
            if row:
                row.value = now.date().isoformat()
            else:
                s.add(AppSetting(key=LAST_KEY, value=now.date().isoformat()))
            s.commit()
        if not queued:
            log.info("Overnight fill: nothing queued")
            return None
        run_id = self.runner.start()
        log.info("Overnight fill started: run %s, %s queued", run_id, queued)
        return run_id

    def start_schedule(self) -> None:
        def loop() -> None:
            self._stop.wait(30)
            while not self._stop.is_set():
                try:
                    self.tick()
                except Exception:  # noqa: BLE001
                    log.exception("Overnight fill check failed")
                self._stop.wait(60)

        threading.Thread(target=loop, name="overnight-fill", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
