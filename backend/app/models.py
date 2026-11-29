"""Database tables: jobs found, applications made, their history, and the question/answer bank."""

from __future__ import annotations

import enum
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class JobStatus(enum.StrEnum):
    NEW = "new"            # just found, not scored yet
    MATCHED = "matched"    # scored and passed the filters
    SKIPPED = "skipped"    # filtered out (see skip_reason)
    APPLIED = "applied"    # an application exists


class JobType(enum.StrEnum):
    INTERNSHIP = "internship"
    FULL_TIME = "full_time"
    UNKNOWN = "unknown"


class AppStatus(enum.StrEnum):
    QUEUED = "queued"                    # matched, waiting for the applier
    NEEDS_INPUT = "needs_input"          # paused on a question you haven't answered before
    NEEDS_REVIEW = "needs_review"        # a site the app can't fill: you apply yourself
    READY_TO_SUBMIT = "ready_to_submit"  # filled in Chrome: you check it and press Submit
    PRACTICED = "practiced"              # older practice runs: filled, not submitted
    SUBMITTED = "submitted"
    INTERVIEW = "interview"
    OFFER = "offer"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"
    FAILED = "failed"                    # the applier hit an error


ACTION_STATUSES = (AppStatus.NEEDS_INPUT, AppStatus.NEEDS_REVIEW, AppStatus.READY_TO_SUBMIT)
PRACTICE_STATUSES = (AppStatus.PRACTICED,)
SENT_STATUSES = (AppStatus.SUBMITTED, AppStatus.INTERVIEW, AppStatus.OFFER, AppStatus.REJECTED)


class SubmitMode(enum.StrEnum):
    # Kept for older records. New applications are always MANUAL: the app fills, you press Submit.
    AUTO = "auto"
    MANUAL = "manual"
    REVIEW = "review"


class QuestionStatus(enum.StrEnum):
    PENDING = "pending"
    ANSWERED = "answered"


application_questions = Table(
    "application_questions",
    Base.metadata,
    Column("application_id", ForeignKey("applications.id", ondelete="CASCADE"), primary_key=True),
    Column("question_id", ForeignKey("questions.id", ondelete="CASCADE"), primary_key=True),
)


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (UniqueConstraint("source", "external_id", name="uq_job_source_external"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(40))  # greenhouse, lever, ashby, linkedin, naukri, ...
    external_id: Mapped[str | None] = mapped_column(String(200))
    url: Mapped[str] = mapped_column(String(1000))
    apply_url: Mapped[str | None] = mapped_column(String(1000))
    remote: Mapped[bool] = mapped_column(default=False)
    priority: Mapped[float | None] = mapped_column(Float, index=True)  # higher = queue first
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime)
    run_id: Mapped[int | None] = mapped_column(Integer)  # discovery run that found it
    company: Mapped[str] = mapped_column(String(200), index=True)
    title: Mapped[str] = mapped_column(String(300))
    location: Mapped[str | None] = mapped_column(String(300))
    job_type: Mapped[JobType] = mapped_column(Enum(JobType, native_enum=False), default=JobType.UNKNOWN)
    compensation: Mapped[str | None] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    role_family: Mapped[str | None] = mapped_column(String(60), index=True)
    match_score: Mapped[float | None] = mapped_column(Float)
    match_reason: Mapped[str | None] = mapped_column(Text)
    status: Mapped[JobStatus] = mapped_column(Enum(JobStatus, native_enum=False), default=JobStatus.NEW, index=True)
    skip_reason: Mapped[str | None] = mapped_column(String(300))
    posted_at: Mapped[datetime | None] = mapped_column(DateTime)
    discovered_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    application: Mapped[Application | None] = relationship(back_populates="job", uselist=False)


class Application(Base):
    __tablename__ = "applications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), unique=True)
    role_family: Mapped[str | None] = mapped_column(String(60), index=True)
    resume_file: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[AppStatus] = mapped_column(
        Enum(AppStatus, native_enum=False), default=AppStatus.QUEUED, index=True
    )
    submit_mode: Mapped[SubmitMode] = mapped_column(Enum(SubmitMode, native_enum=False), default=SubmitMode.AUTO)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)  # unused (kept for older databases)
    screenshot: Mapped[str | None] = mapped_column(String(500))     # last filled-form screenshot (data/ path)
    filled_at: Mapped[datetime | None] = mapped_column(DateTime)
    attempts: Mapped[int] = mapped_column(Integer, default=0)

    job: Mapped[Job] = relationship(back_populates="application")
    answers: Mapped[list[FilledAnswer]] = relationship(
        back_populates="application", cascade="all, delete-orphan", order_by="FilledAnswer.position"
    )
    events: Mapped[list[ApplicationEvent]] = relationship(
        back_populates="application", cascade="all, delete-orphan", order_by="ApplicationEvent.at"
    )
    questions: Mapped[list[Question]] = relationship(secondary=application_questions, back_populates="applications")


class ApplicationEvent(Base):
    __tablename__ = "application_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    kind: Mapped[str] = mapped_column(String(40))  # created, status, note, email, error
    from_status: Mapped[str | None] = mapped_column(String(40))
    to_status: Mapped[str | None] = mapped_column(String(40))
    message: Mapped[str | None] = mapped_column(Text)

    application: Mapped[Application] = relationship(back_populates="events")


class FilledAnswer(Base):
    """What the applier put in each form field last time (so you can check it)."""

    __tablename__ = "filled_answers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    label: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(30))
    required: Mapped[bool] = mapped_column(default=False)
    value: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(30))  # profile, answer_bank, ai, resume, skipped, missing, error
    note: Mapped[str | None] = mapped_column(Text)

    application: Mapped[Application] = relationship(back_populates="answers")


class ApplyRun(Base):
    """One pass of the applier over queued applications."""

    __tablename__ = "apply_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mode: Mapped[str] = mapped_column(String(10))  # practice | live
    status: Mapped[str] = mapped_column(String(20), default="running")
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    processed: Mapped[int] = mapped_column(Integer, default=0)
    practiced: Mapped[int] = mapped_column(Integer, default=0)
    submitted: Mapped[int] = mapped_column(Integer, default=0)
    paused: Mapped[int] = mapped_column(Integer, default=0)      # waiting on your answers / review
    failed: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[list[str] | None] = mapped_column(JSON)
    progress: Mapped[str | None] = mapped_column(String(300))


class AppSetting(Base):
    """Settings you change from the dashboard (e.g. how many forms to fill per run)."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class EmailRecord(Base):
    """A job-related email the app found in your inbox (read-only), and what it concluded from it."""

    __tablename__ = "emails"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    message_id: Mapped[str] = mapped_column(String(500), unique=True, index=True)
    received_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    sender: Mapped[str | None] = mapped_column(String(500))
    subject: Mapped[str | None] = mapped_column(String(1000))
    snippet: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(30))  # received, interview, assessment, rejected, offer, other
    application_id: Mapped[int | None] = mapped_column(ForeignKey("applications.id", ondelete="SET NULL"), index=True)
    match_note: Mapped[str | None] = mapped_column(String(300))
    applied: Mapped[bool] = mapped_column(default=False)    # changed the application's status
    ignored: Mapped[bool] = mapped_column(default=False)    # you dismissed it
    due_at: Mapped[datetime | None] = mapped_column(DateTime)  # assessments: the deadline the email states (UTC)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    application: Mapped[Application | None] = relationship()


class Notification(Base):
    """Notifications sent to you (Mac / email), so the same thing is never sent twice."""

    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(200), unique=True)   # what it was about, e.g. "email:123"
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str | None] = mapped_column(Text)
    channels: Mapped[str | None] = mapped_column(String(100))    # e.g. "mac,email"
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    error: Mapped[str | None] = mapped_column(Text)


class DiscoveryRun(Base):
    """One pass of the job finder over every company board."""

    __tablename__ = "discovery_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trigger: Mapped[str] = mapped_column(String(20), default="manual")  # manual, scheduled, cli
    status: Mapped[str] = mapped_column(String(20), default="running")  # running, done, failed
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    companies_checked: Mapped[int] = mapped_column(Integer, default=0)
    jobs_seen: Mapped[int] = mapped_column(Integer, default=0)
    jobs_new: Mapped[int] = mapped_column(Integer, default=0)
    jobs_matched: Mapped[int] = mapped_column(Integer, default=0)
    jobs_skipped: Mapped[int] = mapped_column(Integer, default=0)
    apps_queued: Mapped[int] = mapped_column(Integer, default=0)
    ai_requests: Mapped[int] = mapped_column(Integer, default=0)
    matcher: Mapped[str | None] = mapped_column(String(80))  # e.g. "gemini-2.5-flash-lite" or "keywords"
    errors: Mapped[list[str] | None] = mapped_column(JSON)
    progress: Mapped[str | None] = mapped_column(String(300))


class AiUsage(Base):
    """Requests sent to the AI per day, so the free-tier quota is never exceeded."""

    __tablename__ = "ai_usage"

    day: Mapped[str] = mapped_column(String(10), primary_key=True)  # YYYY-MM-DD (Pacific time, Gemini's reset)
    requests: Mapped[int] = mapped_column(Integer, default=0)
    exhausted: Mapped[bool] = mapped_column(default=False)  # the API said the daily quota is used up


class Question(Base):
    """One question seen on an application form. Answered once, reused forever."""

    __tablename__ = "questions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(500), unique=True, index=True)  # normalized text
    text: Mapped[str] = mapped_column(Text)
    field_type: Mapped[str] = mapped_column(String(40), default="text")  # text, textarea, select, radio, checkbox
    options: Mapped[list[str] | None] = mapped_column(JSON)
    answer: Mapped[str | None] = mapped_column(Text)
    status: Mapped[QuestionStatus] = mapped_column(
        Enum(QuestionStatus, native_enum=False), default=QuestionStatus.PENDING, index=True
    )
    times_used: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime)

    applications: Mapped[list[Application]] = relationship(
        secondary=application_questions, back_populates="questions"
    )
