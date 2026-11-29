"""Notifications: a Mac notification and/or an email to yourself. Each event is sent once.

Email notifications are sent through your own Gmail (the same app password used to read it), to yourself,
and only for things worth an email: interviews, assessments and offers.
"""

from __future__ import annotations

import logging
import os
import shutil
import smtplib
import subprocess
import sys
from email.message import EmailMessage

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.mail.imap import gmail_settings
from app.models import Notification

log = logging.getLogger(__name__)


def _applescript_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


DASHBOARD = "http://127.0.0.1:8000"


def _notifier() -> str | None:
    """terminal-notifier (Homebrew), which can open a page when you click the notification."""
    return shutil.which("terminal-notifier") or next(
        (p for p in ("/opt/homebrew/bin/terminal-notifier", "/usr/local/bin/terminal-notifier") if os.path.exists(p)), None)


def mac_notify(title: str, body: str, path: str | None = None) -> None:
    """A Mac notification. Clicking it opens the dashboard page it's about (with terminal-notifier installed);
    without it, AppleScript's notifications open Script Editor when clicked."""
    if sys.platform != "darwin":
        return
    tn = _notifier()
    if tn:
        url = DASHBOARD + (path or "/")
        subprocess.run([tn, "-title", title[:100], "-message", body[:240], "-open", url, "-sound", "Glass",
                        "-group", f"jobapps:{hash((title, body)) & 0xFFFFFF}"],
                       check=False, timeout=10, capture_output=True)
        return
    script = f"display notification {_applescript_str(body[:240])} with title {_applescript_str(title[:100])} " \
             f'sound name "Glass"'
    subprocess.run(["osascript", "-e", script], check=False, timeout=10, capture_output=True)


def email_notify(title: str, body: str, path: str | None = None) -> None:
    cfg = gmail_settings()
    if not (cfg["address"] and cfg["password"]):
        raise RuntimeError("Gmail isn't set up (GMAIL_ADDRESS / GMAIL_APP_PASSWORD in .env)")
    msg = EmailMessage()
    msg["Subject"] = f"[Job Applications] {title}"
    msg["From"] = cfg["address"]
    msg["To"] = cfg["notify_to"] or cfg["address"]  # to yourself unless NOTIFY_EMAIL_TO says otherwise
    msg.set_content(f"{body}\n\nOpen it: {DASHBOARD}{path or '/'}\n\n(sent by your Job Applications app)")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as smtp:
        smtp.login(cfg["address"], cfg["password"])
        smtp.send_message(msg)


def notify(session: Session, channels: list[str], key: str, title: str, body: str, *, email: bool = False,
           mac=mac_notify, mailer=email_notify, later: list | None = None, path: str | None = None) -> bool:  # noqa: ANN001
    """Send once per `key`. `email=True` also emails you (if 'email' is one of your notification channels).
    With `later`, the sending is queued there instead (call `deliver(session, later)` after committing), so slow
    network sends never hold the database while other parts of the app need it. Returns True if it's (being) sent."""
    used = []
    if "mac" in channels:
        used.append("mac")
    if email and "email" in channels:
        used.append("email")
    if not used:
        return False
    if session.scalar(select(Notification.id).where(Notification.key == key[:200])):
        return False  # already sent
    row = Notification(key=key[:200], title=title[:300], body=body, channels=",".join(used))
    session.add(row)
    session.flush()
    if later is not None:
        later.append((row.id, used, title, body, mac, mailer, path))
        return True
    _send(row, used, title, body, mac, mailer, path)
    session.flush()
    return True


def deliver(session: Session, pending: list) -> None:
    """Send notifications queued with `notify(..., later=...)`, then record any problems."""
    for row_id, used, title, body, mac, mailer, *rest in pending:
        row = session.get(Notification, row_id)
        if row is not None:
            _send(row, used, title, body, mac, mailer, rest[0] if rest else None)
    pending.clear()
    session.commit()


def _call(fn, title: str, body: str, path: str | None) -> None:  # noqa: ANN001
    """Pass the page along to senders that take it (test doubles may not)."""
    try:
        fn(title, body, path)
    except TypeError:
        fn(title, body)


def _send(row: Notification, used: list[str], title: str, body: str, mac, mailer,  # noqa: ANN001
          path: str | None = None) -> None:
    errors = []
    if "mac" in used:
        try:
            _call(mac, title, body, path)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"mac: {exc}")
    if "email" in used:
        try:
            _call(mailer, title, body, path)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"email: {exc}")
    row.error = "; ".join(errors) or None
    if errors:
        log.warning("Notification problems: %s", row.error)
