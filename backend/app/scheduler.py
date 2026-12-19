"""Runs the job finder in the background: on demand from the dashboard, and every few hours."""

from __future__ import annotations

import logging
import threading
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.discovery import QUICK, run_discovery
from app.models import DiscoveryRun, utcnow
from app.profile import load_profile

log = logging.getLogger(__name__)


class DiscoveryRunner:
    def __init__(self, factory: sessionmaker[Session], settings: Settings):
        self.factory = factory
        self.settings = settings
        self._lock = threading.Lock()
        self._current: int | None = None
        self._stop = threading.Event()
        self._loop: threading.Thread | None = None

    @property
    def running_id(self) -> int | None:
        return self._current

    def mark_interrupted_runs(self) -> None:
        """Runs left 'running' by a previous app session (closed mid-run) are marked failed."""
        with self.factory() as s:
            for r in s.scalars(select(DiscoveryRun).where(DiscoveryRun.status == "running")):
                r.status = "failed"
                r.progress = None
                r.finished_at = r.finished_at or utcnow()
                r.errors = [*(r.errors or []), "Interrupted: the app was closed during this run"]
            s.commit()

    def start(self, trigger: str = "manual") -> int | None:
        """Start a run in a background thread. Returns its id, or None if one is already running."""
        if not self._lock.acquire(blocking=False):
            return None
        try:
            with self.factory() as s:
                run = DiscoveryRun(trigger=trigger, status="running", errors=[], progress="Starting…")
                s.add(run)
                s.commit()
                run_id = run.id
        except Exception:
            self._lock.release()
            raise
        self._current = run_id

        def work() -> None:
            try:
                run_discovery(self.factory, self.settings, run_id=run_id, trigger=trigger)
            except Exception:  # noqa: BLE001  (already recorded on the run)
                log.exception("Discovery run %s failed", run_id)
            finally:
                self._current = None
                self._lock.release()

        threading.Thread(target=work, name=f"discovery-{run_id}", daemon=True).start()
        return run_id

    def interval(self) -> timedelta:
        try:
            hours = load_profile(self.settings.profile_path).settings.discovery_interval_hours
        except Exception:  # noqa: BLE001
            hours = 6
        return timedelta(hours=max(0.5, float(hours)))

    def next_run_at(self):
        with self.factory() as s:
            last = s.scalar(select(DiscoveryRun.started_at).where(DiscoveryRun.trigger != QUICK)
                            .order_by(DiscoveryRun.started_at.desc()).limit(1))
        return (last + self.interval()) if last else utcnow()

    def quick_due(self) -> bool:
        """Applying as jobs are found: between full searches, check the sites the app applies to by itself."""
        minutes = self.quick_minutes()
        if minutes is None:
            return False
        with self.factory() as s:
            last = s.scalar(select(DiscoveryRun.started_at).order_by(DiscoveryRun.started_at.desc()).limit(1))
        return last is None or utcnow() >= last + timedelta(minutes=minutes)

    def quick_minutes(self) -> float | None:
        try:
            st = load_profile(self.settings.profile_path).settings
        except Exception:  # noqa: BLE001
            return None
        return max(15.0, st.quick_search_minutes) if st.apply_as_found and st.quick_search_minutes > 0 else None

    def start_schedule(self) -> None:
        def loop() -> None:
            self._stop.wait(20)  # let the app finish starting
            while not self._stop.is_set():
                try:
                    if utcnow() >= self.next_run_at() and self._current is None:
                        self.start("scheduled")
                    elif self._current is None and self.quick_due():
                        self.start(QUICK)
                except Exception:  # noqa: BLE001
                    log.exception("Scheduler check failed")
                self._stop.wait(300)

        self._loop = threading.Thread(target=loop, name="discovery-schedule", daemon=True)
        self._loop.start()

    def stop(self) -> None:
        self._stop.set()
