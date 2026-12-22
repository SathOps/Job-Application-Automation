"""Checks your inbox in the background: every N minutes while the app runs, or on demand."""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timedelta

from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.mail.imap import gmail_settings
from app.mail.sync import _save, check_inbox
from app.models import AppSetting, utcnow
from app.profile import load_profile_with_raw

log = logging.getLogger(__name__)


class MailWatcher:
    def __init__(self, factory: sessionmaker[Session], settings: Settings):
        self.factory, self.settings = factory, settings
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.running = False

    @property
    def configured(self) -> bool:
        cfg = gmail_settings()
        return bool(cfg["address"] and cfg["password"])

    def _minutes(self) -> float:
        try:
            raw = load_profile_with_raw(self.settings.profile_path)[1]
            return max(5.0, float((raw.get("settings") or {}).get("gmail_check_minutes", 30)))
        except Exception:  # noqa: BLE001
            return 30.0

    def _due(self, waited: float) -> bool:
        """Every `gmail_check_minutes`; every 5 while the extension is filling forms, so what you send shows up soon."""
        if waited >= self._minutes():
            return True
        if waited < 5:
            return False
        with self.factory() as s:
            row = s.get(AppSetting, "extension_last_seen")
            try:
                return bool(row) and utcnow() - datetime.fromisoformat(row.value) < timedelta(minutes=15)
            except (TypeError, ValueError):
                return False

    def _enabled(self) -> bool:
        try:
            return bool(load_profile_with_raw(self.settings.profile_path)[0].settings.gmail_status_tracking)
        except Exception:  # noqa: BLE001
            return False

    def check(self, days: int = 30) -> dict:
        """Check now (blocking). Raises if another check is running or Gmail isn't set up."""
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("Already checking your inbox")
        self.running = True
        try:
            profile = load_profile_with_raw(self.settings.profile_path)[0]
            with self.factory() as s:
                try:
                    result = check_inbox(s, profile, days=days)
                    _save(s, "mail_last_error", "")
                    s.commit()
                    return result
                except Exception as exc:
                    s.rollback()
                    _save(s, "mail_last_error", json.dumps({"at": utcnow().isoformat(), "error": str(exc)[:300]}))
                    s.commit()
                    raise
        finally:
            self.running = False
            self._lock.release()

    def check_in_background(self, days: int = 30) -> bool:
        if self.running:
            return False

        def work() -> None:
            try:
                self.check(days)
            except Exception as exc:  # noqa: BLE001  (recorded in mail_last_error)
                log.warning("Inbox check failed: %s", exc)

        threading.Thread(target=work, name="mail-check", daemon=True).start()
        return True

    def start_schedule(self) -> None:
        def loop() -> None:
            self._stop.wait(45)  # let the app start first
            while not self._stop.is_set():
                if self.configured and self._enabled() and not self.running:
                    first = False
                    with self.factory() as s:
                        first = s.get(AppSetting, "mail_last_result") is None
                    try:
                        self.check(days=60 if first else 7)
                    except Exception as exc:  # noqa: BLE001
                        log.warning("Scheduled inbox check failed: %s", exc)
                waited = 0
                while not self._stop.wait(60):
                    waited += 1
                    try:
                        if self._due(waited):
                            break
                    except Exception:  # noqa: BLE001  (the database is busy: look again in a minute)
                        log.debug("Couldn't tell if an inbox check is due", exc_info=True)

        threading.Thread(target=loop, name="mail-schedule", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
