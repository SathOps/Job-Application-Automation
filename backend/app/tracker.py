"""Tracker logic shared by the API and (in later phases) the job finder and form filler.

Every status change goes through `set_status`, so the timeline on each application is complete.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    AppStatus,
    Application,
    ApplicationEvent,
    Job,
    JobStatus,
    JobType,
    Question,
    QuestionStatus,
    SubmitMode,
    utcnow,
)
from app.profile import Profile

# Which status changes make sense. Anything not listed is rejected, so a typo or a bug in the
# applier can't, say, move an offer back to "queued".
ALLOWED_TRANSITIONS: dict[AppStatus, set[AppStatus]] = {
    AppStatus.QUEUED: {AppStatus.NEEDS_INPUT, AppStatus.NEEDS_REVIEW, AppStatus.READY_TO_SUBMIT,
                       AppStatus.SUBMITTED, AppStatus.FAILED, AppStatus.WITHDRAWN, AppStatus.PRACTICED},
    AppStatus.NEEDS_INPUT: {AppStatus.QUEUED, AppStatus.NEEDS_REVIEW, AppStatus.READY_TO_SUBMIT,
                            AppStatus.WITHDRAWN, AppStatus.FAILED, AppStatus.PRACTICED},
    AppStatus.NEEDS_REVIEW: {AppStatus.QUEUED, AppStatus.NEEDS_INPUT, AppStatus.READY_TO_SUBMIT,
                             AppStatus.SUBMITTED, AppStatus.WITHDRAWN, AppStatus.FAILED},
    AppStatus.READY_TO_SUBMIT: {AppStatus.SUBMITTED, AppStatus.QUEUED, AppStatus.WITHDRAWN, AppStatus.FAILED},
    AppStatus.PRACTICED: {AppStatus.QUEUED, AppStatus.NEEDS_INPUT, AppStatus.NEEDS_REVIEW, AppStatus.READY_TO_SUBMIT,
                          AppStatus.WITHDRAWN, AppStatus.FAILED},
    AppStatus.SUBMITTED: {AppStatus.INTERVIEW, AppStatus.OFFER, AppStatus.REJECTED, AppStatus.WITHDRAWN},
    AppStatus.INTERVIEW: {AppStatus.INTERVIEW, AppStatus.OFFER, AppStatus.REJECTED, AppStatus.WITHDRAWN},
    AppStatus.OFFER: {AppStatus.WITHDRAWN},
    AppStatus.REJECTED: {AppStatus.INTERVIEW},  # rejection emails are sometimes wrong
    AppStatus.WITHDRAWN: set(),
    AppStatus.FAILED: {AppStatus.QUEUED, AppStatus.NEEDS_REVIEW, AppStatus.WITHDRAWN},
}


class TransitionError(ValueError):
    pass


def normalize_question(text: str) -> str:
    """Key used to recognise the same question across different forms."""
    from app.apply.formscan import strip_noise

    text = strip_noise(text).lower().replace("*", " ")
    text = re.sub(r"\(.*?(required|optional).*?\)", " ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def submit_mode_for(job: Job, profile: Profile) -> SubmitMode:  # noqa: ARG001
    """You always submit: the app only ever fills forms in."""
    return SubmitMode.MANUAL


def upsert_job(session: Session, **fields) -> tuple[Job, bool]:
    """Insert a job, or return the existing one with the same source + external id. Returns (job, created)."""
    existing = None
    if fields.get("external_id"):
        existing = session.scalar(
            select(Job).where(Job.source == fields["source"], Job.external_id == fields["external_id"])
        )
    if existing is None and fields.get("url"):
        existing = session.scalar(select(Job).where(Job.url == fields["url"]))
    if existing is not None:
        return existing, False
    fields.setdefault("job_type", JobType.UNKNOWN)
    job = Job(**fields)
    session.add(job)
    session.flush()
    return job, True


def create_application(session: Session, job: Job, profile: Profile, resume_dir_name: str = "resumes") -> Application:
    if job.application is not None:
        return job.application
    if profile.is_blacklisted(job.company):
        raise TransitionError(f"{job.company} is on your never-apply list")
    fam = profile.family(job.role_family) if job.role_family else None
    app = Application(
        job=job,
        role_family=job.role_family,
        resume_file=f"{resume_dir_name}/{fam.resume}" if fam else None,
        status=AppStatus.QUEUED,
        submit_mode=submit_mode_for(job, profile),
    )
    job.status = JobStatus.APPLIED
    session.add(app)
    session.flush()
    app.events.append(ApplicationEvent(kind="created", to_status=app.status.value,
                                       message="Queued: the app will fill it in for you to submit"))
    return app


def set_status(session: Session, app: Application, new: AppStatus, message: str | None = None,
               *, at: datetime | None = None, force: bool = False) -> Application:
    old = app.status
    if new == old and new != AppStatus.INTERVIEW:
        return app
    if not force and new not in ALLOWED_TRANSITIONS[old]:
        raise TransitionError(f"Can't move an application from '{old.value}' to '{new.value}'")
    when = at or utcnow()
    app.status = new
    app.updated_at = when
    if new == AppStatus.SUBMITTED and app.submitted_at is None:
        app.submitted_at = when
    app.events.append(ApplicationEvent(kind="status", from_status=old.value, to_status=new.value,
                                       message=message, at=when))
    session.flush()
    return app


def add_note(session: Session, app: Application, message: str) -> Application:
    app.events.append(ApplicationEvent(kind="note", message=message))
    app.updated_at = utcnow()
    session.flush()
    return app


def record_question(session: Session, text: str, *, field_type: str = "text",
                    options: Iterable[str] | None = None, application: Application | None = None) -> Question:
    """Register a question seen on a form. Reuses the existing one if it was seen before."""
    key = normalize_question(text)
    q = session.scalar(select(Question).where(Question.key == key))
    if q is None:
        q = Question(key=key, text=text.strip(), field_type=field_type,
                     options=list(options) if options else None, status=QuestionStatus.PENDING)
        session.add(q)
        session.flush()
    if application is not None and application not in q.applications:
        q.applications.append(application)
        session.flush()
    return q


def question_at(text: str, company: str) -> str:
    """The same question asked for one company only, because its list doesn't offer your usual answer."""
    return f"{text.strip()} [{company.strip()}]"


def ask(session: Session, text: str, *, options: Iterable[str] | None = None, application: Application,
        field_type: str = "text") -> Question:
    """Ask you about a field the app couldn't fill. When you already answered this question but that answer isn't in
    this form's list, it's asked again for this company with the options shown (it used to stay stuck, unseen)."""
    opts = list(options) if options else None
    q = session.scalar(select(Question).where(Question.key == normalize_question(text)))
    if q is not None and q.status == QuestionStatus.ANSWERED and opts:
        q = record_question(session, question_at(text, application.job.company), field_type=field_type, options=opts,
                            application=application)
        if q.status == QuestionStatus.ANSWERED:  # this company's list changed too
            q.status = QuestionStatus.PENDING
    else:
        q = record_question(session, text, field_type=field_type, options=opts, application=application)
    if opts and q.status != QuestionStatus.ANSWERED:
        q.options = opts  # the list as it is now
        session.flush()
    return q


def known_answer(session: Session, text: str) -> str | None:
    q = session.scalar(select(Question).where(Question.key == normalize_question(text)))
    if q is None or q.status != QuestionStatus.ANSWERED:
        return None
    q.times_used += 1
    return q.answer


def answer_question(session: Session, question: Question, answer: str) -> list[Application]:
    """Save your answer, then resume every application that was only waiting on answers.

    Returns the applications that moved back to the queue.
    """
    answer = answer.strip()
    if not answer:
        raise ValueError("Answer can't be empty")
    question.answer = answer
    question.status = QuestionStatus.ANSWERED
    question.answered_at = utcnow()
    resumed = []
    for app in question.applications:
        if app.status != AppStatus.NEEDS_INPUT:
            continue
        if all(q.status == QuestionStatus.ANSWERED for q in app.questions):
            set_status(session, app, AppStatus.QUEUED, "All new questions answered; back in the queue")
            resumed.append(app)
    session.flush()
    return resumed


def applied_before(session: Session, company: str) -> bool:
    """Answer for 'Have you applied here before?' from the tracker (submitted or later)."""
    from app.models import SENT_STATUSES

    norm = "".join(ch for ch in company.lower() if ch.isalnum())
    rows = session.execute(
        select(Job.company).join(Application).where(Application.status.in_(SENT_STATUSES))
    ).scalars()
    return any("".join(ch for ch in c.lower() if ch.isalnum()) == norm for c in rows)


def count_by_status(session: Session) -> dict[str, int]:
    rows = session.execute(select(Application.status, func.count()).group_by(Application.status)).all()
    counts = {s.value: 0 for s in AppStatus}
    counts.update({status.value: n for status, n in rows})
    return counts
