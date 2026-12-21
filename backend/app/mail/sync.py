"""Checks your inbox and moves applications forward: received → submitted, interview, assessment, rejected, offer.

Statuses only ever move forward (an old confirmation email never undoes an interview). An email about a company you
have no application for (you applied outside the app), or one older than the application the app has there, adds that
application to your tracker from the email, so you aren't asked to link it yourself.
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import tracker
from app.mail.deadline import find_deadline
from app.mail.classify import (Candidate, classify, company_from_mail, company_tokens, is_ai_interview, match,
                                title_from_mail, title_rank)
from app.mail.imap import GmailReader, Mail, gmail_settings
from app.models import AppSetting, AppStatus, Application, ApplicationEvent, EmailRecord, Job, JobStatus, SubmitMode, utcnow
from app.sources import strip_css
from app.mail.markread import MARK_READ_KINDS, mark_read
from app.notify import deliver, notify
from app.profile import Profile

LABEL = {"received": "Application received", "interview": "Interview invite", "assessment": "Assessment / test",
         "rejected": "Rejection", "offer": "Offer", "other": "Other"}
EMAIL_SOURCE = "email"  # Job.source for applications added from your inbox
ADDED_NOTE = "Added to your tracker from this email (you applied outside the app)"
DUPLICATE_NOTE = "Same email as one you got earlier"
DISMISSED_NOTE = "You dismissed this kind of email from this sender before"
DUPLICATE_WITHIN = timedelta(days=21)
NOTIFY_WITHIN = timedelta(days=2)  # older emails (e.g. the first check's 60-day backlog) are recorded silently
BEFORE_SUBMIT = (AppStatus.QUEUED, AppStatus.READY_TO_SUBMIT, AppStatus.NEEDS_INPUT, AppStatus.NEEDS_REVIEW,
                 AppStatus.PRACTICED, AppStatus.FAILED)
# kind -> statuses it may move an application out of
MOVES = {
    "received": (BEFORE_SUBMIT, AppStatus.SUBMITTED),
    # a test or AI interview is a task for you, not an interview: the application stays at Submitted
    "assessment": (BEFORE_SUBMIT, AppStatus.SUBMITTED),
    "interview": (BEFORE_SUBMIT + (AppStatus.SUBMITTED, AppStatus.REJECTED), AppStatus.INTERVIEW),
    "rejected": (BEFORE_SUBMIT + (AppStatus.SUBMITTED, AppStatus.INTERVIEW), AppStatus.REJECTED),
    "offer": (BEFORE_SUBMIT + (AppStatus.SUBMITTED, AppStatus.INTERVIEW), AppStatus.OFFER),
}


def candidates(session: Session) -> list[Candidate]:
    rows = session.scalars(select(Application).options(selectinload(Application.job))
                           .where(Application.status != AppStatus.WITHDRAWN)).all()
    return [Candidate(a.id, a.job.company, a.job.title, a.created_at) for a in rows]


def apply_email(session: Session, rec: EmailRecord, app: Application) -> bool:
    """Move `app` according to the email. Returns True if its status changed."""
    move = MOVES.get(rec.kind)
    if not move:
        return False
    if rec.received_at and app.created_at and rec.received_at < app.created_at - timedelta(days=1):
        rec.match_note = (rec.match_note or "") + " · older than this application, so not applied"
        return False
    allowed_from, to = move
    msg = f"{LABEL[rec.kind]} email: “{(rec.subject or '')[:120]}”"
    if rec.kind == "assessment":
        if app.status in allowed_from:
            tracker.set_status(session, app, to, f"{msg} (submitted, seen from your inbox)", at=rec.received_at,
                               force=True)
            return True
        tracker.add_note(session, app, f"⏰ {msg}: do it before the deadline")
        return False
    if app.status == to and to == AppStatus.INTERVIEW:
        tracker.add_note(session, app, f"Another {LABEL[rec.kind].lower()} email: “{(rec.subject or '')[:120]}”")
        return False
    if app.status not in allowed_from:
        return False
    if to != AppStatus.SUBMITTED and app.status in BEFORE_SUBMIT:  # it was clearly submitted
        tracker.set_status(session, app, AppStatus.SUBMITTED, "Submitted (seen from your inbox)", at=rec.received_at,
                           force=True)
    tracker.set_status(session, app, to, msg, at=rec.received_at, force=True)
    return True


def adopt(session: Session, mail: Mail, cands: list[Candidate]) -> Application | None:
    """Add the application an email is about to your tracker (you applied somewhere the app didn't). None if the
    email doesn't say which company it's from."""
    company = company_from_mail(mail)
    if not company:
        return None
    title = title_from_mail(mail)
    key = "-".join(company_tokens(company) or [company.lower()]) + ":" + re.sub(r"[^a-z0-9]+", "-", title.lower())
    job = session.scalar(select(Job).where(Job.source == EMAIL_SOURCE, Job.external_id == key[:200]))
    if job is not None and job.application is not None:
        return job.application
    when = mail.received_at or utcnow()
    if job is None:
        job = Job(source=EMAIL_SOURCE, external_id=key[:200], url="", company=company[:200], title=title[:300],
                  status=JobStatus.APPLIED, discovered_at=when, last_seen_at=when)
        session.add(job)
    app = Application(job=job, status=AppStatus.SUBMITTED, submit_mode=SubmitMode.MANUAL, created_at=when,
                      updated_at=when, submitted_at=when)
    session.add(app)
    session.flush()
    app.events.append(ApplicationEvent(kind="created", to_status=app.status.value, at=when,
                                       message=f"Added from your inbox: “{(mail.subject or '')[:120]}”"))
    cands.append(Candidate(app.id, job.company, job.title, app.created_at))
    return app


def _duplicate_of(session: Session, rec: EmailRecord) -> EmailRecord | None:
    """An earlier email with the same sender, subject and meaning (some companies send the same thing twice)."""
    if not rec.received_at:
        return None
    return session.scalar(select(EmailRecord).where(
        EmailRecord.id != rec.id, EmailRecord.sender == rec.sender, EmailRecord.subject == rec.subject,
        EmailRecord.kind == rec.kind, EmailRecord.received_at <= rec.received_at,
        EmailRecord.received_at >= rec.received_at - DUPLICATE_WITHIN,
    ).order_by(EmailRecord.received_at).limit(1))


def _waiting(session: Session, rec: EmailRecord) -> dict[int, Application]:
    """Forms filled in before this email came that no receipt has arrived for yet."""
    if not rec.received_at:
        return {}
    rows = session.scalars(select(Application).options(selectinload(Application.job)).where(
        Application.status == AppStatus.READY_TO_SUBMIT, Application.filled_at.is_not(None), Application.filled_at <= rec.received_at))
    return {a.id: a for a in rows}


def _dismissed_before(session: Session, rec: EmailRecord) -> bool:
    """You said an earlier email of this kind from this sender wasn't about your applications."""
    return bool(rec.sender) and session.scalar(select(EmailRecord.id).where(
        EmailRecord.id != rec.id, EmailRecord.sender == rec.sender, EmailRecord.kind == rec.kind,
        EmailRecord.ignored.is_(True), EmailRecord.application_id.is_(None),
        EmailRecord.match_note.is_distinct_from(DUPLICATE_NOTE)).limit(1)) is not None


def resolve(session: Session, rec: EmailRecord, mail: Mail, cands: list[Candidate]) -> Application | None:
    """Work out which application a job email is about (adding it to your tracker if needed) and apply it.
    Returns the application, or None if it's a duplicate, dismissed, or doesn't say which company it's from."""
    if _dismissed_before(session, rec):
        rec.ignored, rec.match_note = True, DISMISSED_NOTE
        return None
    waiting = _waiting(session, rec) if rec.kind == "received" else {}
    pool = [replace(c, waiting=c.application_id in waiting) for c in cands] if waiting else cands
    dup = _duplicate_of(session, rec)
    if dup is not None and dup.application:
        # the same subject, but for another form at that company: one filled in since, or one this email names (two
        # sent within a minute, Astranis 2026-12-19)
        named = title_rank(dup.application.job.title, mail)
        if any(a.id != dup.application_id and a.job.company.lower() == dup.application.job.company.lower()
               and (a.filled_at > dup.received_at or title_rank(a.job.title, mail) > named) for a in waiting.values()):
            dup = None
    if dup is not None:
        rec.application_id, rec.ignored, rec.match_note = dup.application_id, True, DUPLICATE_NOTE
        return None
    # applications created well after the email can't be what it's about (it's an earlier application there)
    limit = (mail.received_at + timedelta(days=1)) if mail.received_at else None
    usable = [c for c in pool if limit is None or c.created_at is None or c.created_at <= limit]
    app_id, note = match(mail, usable)
    app = session.get(Application, app_id) if app_id else None
    if app is None:
        app = adopt(session, mail, cands)
        if app is None:
            rec.match_note = note
            return None
        note = ADDED_NOTE
    rec.application_id, rec.match_note = app.id, note
    rec.applied = apply_email(session, rec, app) or note == ADDED_NOTE
    return app


def process(session: Session, mails: list[Mail], profile: Profile, later: list | None = None) -> dict:
    cands = candidates(session)
    stats = {"seen": len(mails), "job_emails": 0, "updated": 0, "added": 0, "unmatched": 0, "notified": 0}
    channels = list(profile.settings.notifications or [])
    for m in sorted(mails, key=lambda x: x.received_at or utcnow()):
        if session.scalar(select(EmailRecord.id).where(EmailRecord.message_id == m.message_id)):
            continue
        kind = classify(m)
        rec = EmailRecord(message_id=m.message_id[:500], received_at=m.received_at, sender=m.sender[:500],
                          subject=m.subject[:1000], snippet=m.body[:600], kind=kind,
                          due_at=find_deadline(f"{m.subject}\n{m.body}", m.received_at) if kind == "assessment" else None)
        session.add(rec)
        session.flush()
        if kind == "other":
            continue
        stats["job_emails"] += 1
        app = resolve(session, rec, m, cands)
        if rec.ignored:  # a duplicate, or a sender you've dismissed before: no ping
            continue
        if app is None:
            stats["unmatched"] += 1
        elif rec.match_note == ADDED_NOTE:
            stats["added"] += 1
        elif rec.applied:
            stats["updated"] += 1
        recent = m.received_at is None or m.received_at >= utcnow() - NOTIFY_WITHIN
        if kind == "assessment" and rec.due_at and rec.due_at < utcnow():
            recent = False  # already past its deadline: no alert for something you can't do any more
        if recent and kind in ("interview", "assessment", "offer", "rejected"):
            who = app.job.company if app else (m.sender.split("<")[0].strip() or m.sender_domain)
            task = "AI interview" if kind == "assessment" and is_ai_interview(m) else "Assessment"
            offer = f"🎉 Offer from {who}" if app else f"Possible offer from {who}: check it, it isn't linked to an application"
            title = {"offer": offer, "interview": f"Interview invite from {who}",
                     "assessment": f"⏰ Urgent: {task} from {who}, do it before the deadline",
                     "rejected": f"Update from {who}"}[kind]
            body = m.subject + ("" if app else " (not matched to an application yet: link it on the Inbox page)")
            if notify(session, channels, f"email:{m.message_id}"[:200], title, body, email=kind != "rejected",
                      later=later, path=f"/inbox?kind={kind}"):
                stats["notified"] += 1
    session.flush()
    return stats


def resolve_waiting(session: Session) -> int:
    """Go back over job emails still waiting for you to link them and resolve the ones the app now can (older
    versions of the app asked about every email from a company it didn't know). Returns how many it resolved."""
    waiting = session.scalars(select(EmailRecord).where(
        EmailRecord.kind != "other", EmailRecord.application_id.is_(None), EmailRecord.ignored.is_(False))
        .order_by(EmailRecord.received_at)).all()
    if not waiting:
        return 0
    cands = candidates(session)
    done = 0
    for rec in waiting:
        rec.snippet = strip_css(rec.snippet)
        sender = rec.sender or ""
        addr = sender.split("<")[-1].strip(" >")
        m = Mail(message_id=rec.message_id, received_at=rec.received_at, sender=sender,
                 sender_domain=addr.split("@")[-1].lower() if "@" in addr else "", subject=rec.subject or "",
                 body=rec.snippet or "")
        resolve(session, rec, m, cands)
        done += rec.application_id is not None or rec.ignored
    session.flush()
    return done


def check_inbox(session: Session, profile: Profile, *, days: int = 30, reader: GmailReader | None = None) -> dict:
    cfg = gmail_settings()
    if reader is None:
        if not (cfg["address"] and cfg["password"]):
            raise RuntimeError("Gmail isn't set up yet: add GMAIL_ADDRESS and GMAIL_APP_PASSWORD to .env")
        reader = GmailReader(cfg["address"], cfg["password"])
    known = set(session.scalars(select(EmailRecord.message_id)))
    mails = reader.fetch(days, known)  # network: done before touching the database
    pending: list = []
    stats = process(session, mails, profile, later=pending)
    stats["resolved_earlier"] = resolve_waiting(session)
    stats["checked_at"] = utcnow().isoformat()
    _save(session, "mail_last_result", json.dumps(stats))
    session.commit()
    deliver(session, pending)  # Mac notifications / emails go out after the database is free again
    receipts = [m.message_id for m in mails if session.scalar(select(EmailRecord.id).where(
        EmailRecord.message_id == m.message_id, EmailRecord.kind.in_(MARK_READ_KINDS)))]
    if receipts:
        try:  # "thanks for applying" receipts: marked read so your inbox shows only what needs you
            stats["marked_read"] = mark_read(reader.address, reader.password, receipts, imap_factory=reader.imap_factory)
        except Exception as exc:  # noqa: BLE001 - never let this break the inbox check
            stats["marked_read_error"] = str(exc)[:200]
    return stats


def _save(session: Session, key: str, value: str) -> None:
    row = session.get(AppSetting, key)
    if row:
        row.value = value
    else:
        session.add(AppSetting(key=key, value=value))
