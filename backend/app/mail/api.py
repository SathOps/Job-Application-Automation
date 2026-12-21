"""Dashboard API for the inbox: status, check now, detected emails, link / ignore, test notification."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.api import get_session, get_settings
from app.config import Settings
from app.mail.imap import gmail_settings
from app.mail.sync import EMAIL_SOURCE, LABEL, apply_email
from app.models import AppSetting, Application, ApplicationEvent, AppStatus, EmailRecord, Job, Notification
from app.sources import strip_css
from app.notify import notify
from app.profile import load_profile_with_raw

router = APIRouter(prefix="/api/mail")


def _watcher(request: Request):
    return request.app.state.mail_watcher


def _setting(session: Session, key: str):
    row = session.get(AppSetting, key)
    if not row or not row.value:
        return None
    try:
        return json.loads(row.value)
    except json.JSONDecodeError:
        return None


def _gmail_url(message_id: str | None) -> str | None:
    """Opens this exact email in Gmail (in your browser, signed in as the inbox the app reads)."""
    from urllib.parse import quote

    if not message_id or not message_id.startswith("<"):
        return None
    who = gmail_settings().get("address")
    q = quote(f"rfc822msgid:{message_id.strip('<>')}", safe="")
    return f"https://mail.google.com/mail/u/{quote(who) if who else 0}/#search/{q}"


def _email_out(r: EmailRecord) -> dict:
    app = r.application
    return {"id": r.id, "received_at": r.received_at, "sender": r.sender, "subject": r.subject,
            "snippet": strip_css(r.snippet),
            "kind": r.kind, "label": LABEL.get(r.kind, r.kind), "applied": r.applied, "ignored": r.ignored,
            "match_note": r.match_note, "application_id": r.application_id, "gmail_url": _gmail_url(r.message_id),
            "due_at": r.due_at,
            "application": {"company": app.job.company, "title": app.job.title, "status": app.status.value,
                            "added_from_email": app.job.source == EMAIL_SOURCE} if app else None}


def _not_overdue():
    """Assessments past their deadline drop off the Inbox (you asked, 2026-11-29); everything else stays."""
    from sqlalchemy import and_, not_

    from app.models import utcnow

    return not_(and_(EmailRecord.kind == "assessment", EmailRecord.due_at.is_not(None), EmailRecord.due_at < utcnow()))


@router.get("/status")
def status(request: Request, session: Session = Depends(get_session), settings: Settings = Depends(get_settings)) -> dict:
    cfg = gmail_settings()
    profile = load_profile_with_raw(settings.profile_path)[0]
    counts = dict(session.execute(select(EmailRecord.kind, func.count())  # dismissed and duplicate emails don't count
                                  .where(EmailRecord.kind != "other", EmailRecord.ignored.is_(False), _not_overdue())
                                  .group_by(EmailRecord.kind)).all())
    unmatched = session.scalar(select(func.count()).select_from(EmailRecord).where(
        EmailRecord.kind != "other", EmailRecord.application_id.is_(None), EmailRecord.ignored.is_(False))) or 0
    return {
        "configured": bool(cfg["address"] and cfg["password"]),
        "address": cfg["address"] or None,
        "enabled": bool(profile.settings.gmail_status_tracking),
        "channels": list(profile.settings.notifications or []),
        "checking": _watcher(request).running,
        "last_result": _setting(session, "mail_last_result"),
        "last_error": _setting(session, "mail_last_error"),
        "counts": counts,
        "unmatched": unmatched,
    }


@router.post("/check", status_code=202)
def check_now(request: Request, days: int = Query(30, ge=1, le=365)) -> dict:
    w = _watcher(request)
    if not w.configured:
        raise HTTPException(409, "Gmail isn't set up yet: add GMAIL_APP_PASSWORD to .env and restart the app")
    if not w.check_in_background(days):
        raise HTTPException(409, "Already checking your inbox")
    return {"started": True}


@router.get("/emails")
def emails(kind: str | None = None, unmatched: bool = False, limit: int = Query(100, ge=1, le=500),
           session: Session = Depends(get_session)) -> list[dict]:
    stmt = (select(EmailRecord).options(selectinload(EmailRecord.application).selectinload(Application.job))
            .where(EmailRecord.kind != "other", _not_overdue()))
    if kind:
        stmt = stmt.where(EmailRecord.kind == kind)
    if unmatched:
        stmt = stmt.where(EmailRecord.application_id.is_(None), EmailRecord.ignored.is_(False))
    rows = session.scalars(stmt.order_by(EmailRecord.received_at.desc().nulls_last()).limit(limit)).all()
    return [_email_out(r) for r in rows]


class LinkIn(BaseModel):
    application_id: int


@router.post("/emails/{email_id}/link")
def link(email_id: int, body: LinkIn, session: Session = Depends(get_session)) -> dict:
    rec = session.get(EmailRecord, email_id)
    app = session.get(Application, body.application_id)
    if rec is None or app is None:
        raise HTTPException(404, "Email or application not found")
    rec.application_id = app.id
    rec.ignored = False
    rec.match_note = "Linked by you"
    rec.applied = apply_email(session, rec, app) or rec.applied
    session.flush()
    session.refresh(rec)
    return _email_out(rec)


@router.post("/emails/{email_id}/ignore")
def ignore(email_id: int, session: Session = Depends(get_session)) -> dict:
    """Not about your applications. If the app added an application to your tracker from this email, that
    application (and its link to every email) goes too."""
    rec = session.get(EmailRecord, email_id)
    if rec is None:
        raise HTTPException(404, "Email not found")
    app = rec.application
    if app is not None and app.job.source == EMAIL_SOURCE:
        for other in session.scalars(select(EmailRecord).where(EmailRecord.application_id == app.id)):
            other.application_id, other.applied, other.ignored = None, False, True
            other.match_note = "You said this isn't one of your applications"
        job = app.job
        session.delete(app)
        session.delete(job)
    rec.ignored = True
    session.flush()
    session.refresh(rec)
    return _email_out(rec)


@router.post("/test-notification")
def test_notification(session: Session = Depends(get_session), settings: Settings = Depends(get_settings)) -> dict:
    profile = load_profile_with_raw(settings.profile_path)[0]
    channels = list(profile.settings.notifications or [])
    n = session.scalar(select(func.count()).select_from(Notification)) or 0
    sent = notify(session, channels, f"test:{n + 1}", "Test notification",
                  "Notifications from your Job Applications app are working. Click to open the Inbox.", email=True,
                  path="/inbox")
    row = session.scalar(select(Notification).order_by(Notification.id.desc()).limit(1))
    return {"sent": sent, "channels": row.channels if row else "", "error": row.error if row else None}


def label_codes(session: Session, codes: list[dict]) -> list[dict]:
    """Say which form each code is for. The email names only the company, so with several forms at one company you had
    to guess (four Agoda codes in two minutes, 2026-12-19). The code arrives seconds before the app reports the form
    as waiting for it. Codes of applications already sent, and older codes of a form filled again, are left out."""
    norm = lambda x: "".join(ch for ch in (x or "").lower() if ch.isalnum())  # noqa: E731
    if not codes:
        return []
    times = [datetime.fromisoformat(c["received_at"]).astimezone(UTC).replace(tzinfo=None) for c in codes]
    waits = session.execute(
        select(ApplicationEvent.id, ApplicationEvent.at, Application, Job).join(Application, ApplicationEvent.application_id == Application.id)
        .join(Job, Application.job_id == Job.id)
        .where(ApplicationEvent.at >= min(times) - timedelta(seconds=30), ApplicationEvent.message.contains("emailed you a security code"))
    ).all()
    pairs = sorted((abs((at - when).total_seconds()), i, eid) for i, (c, when) in enumerate(zip(codes, times, strict=True))
                   for eid, at, _, job in waits
                   if -10 <= (at - when).total_seconds() <= 60 and norm(c["company"]) and
                   (norm(job.company).startswith(norm(c["company"])) or norm(c["company"]).startswith(norm(job.company))))
    mine: dict[int, int] = {}
    for _, i, eid in pairs:
        if i not in mine and eid not in mine.values():
            mine[i] = eid
    forms = {eid: (app, job) for eid, _, app, job in waits}
    out, seen = [], set()
    for i, c in enumerate(codes):  # newest first
        app, job = forms[mine[i]] if i in mine else (None, None)
        if app is not None and (app.status != AppStatus.READY_TO_SUBMIT or app.id in seen):
            continue
        if app is not None:
            seen.add(app.id)
        out.append({**c, "title": job.title if job else None})
    return out


@router.get("/codes")
def security_codes(session: Session = Depends(get_session)) -> dict:
    """Codes job sites emailed you in the last hour, read live from your inbox (never saved, never typed in)."""
    from app.mail.codes import recent_codes
    from app.mail.imap import GmailReader

    cfg = gmail_settings()
    if not cfg.get("address") or not cfg.get("password"):
        return {"codes": [], "error": "Gmail isn't connected"}
    try:
        return {"codes": label_codes(session, recent_codes(GmailReader(cfg["address"], cfg["password"])))}
    except Exception as exc:  # noqa: BLE001
        return {"codes": [], "error": str(exc).splitlines()[0][:200]}


@router.get("/emails/{email_id}/links")
def email_links(email_id: int, session: Session = Depends(get_session)) -> dict:
    """The test / interview / scheduling links in this email, read live from your inbox (read-only, not saved)."""
    from app.mail.imap import GmailReader
    from app.mail.links import extract_links

    r = session.get(EmailRecord, email_id)
    if r is None:
        raise HTTPException(404, "Email not found")
    cfg = gmail_settings()
    if not cfg.get("address") or not cfg.get("password"):
        return {"links": [], "error": "Gmail isn't connected"}
    try:
        raw = GmailReader(cfg["address"], cfg["password"]).raw_by_message_id(r.message_id)
    except Exception as exc:  # noqa: BLE001
        return {"links": [], "error": str(exc).splitlines()[0][:200]}
    if raw is None:
        return {"links": [], "error": "That email isn't in your inbox any more"}
    return {"links": extract_links(raw)}
