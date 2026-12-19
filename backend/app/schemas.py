"""API response and request shapes."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models import AppStatus, JobStatus, JobType, QuestionStatus, SubmitMode


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class JobOut(ORM):
    id: int
    source: str
    url: str
    company: str
    title: str
    location: str | None
    job_type: JobType
    compensation: str | None
    role_family: str | None
    match_score: float | None
    match_reason: str | None
    posted_at: datetime | None
    discovered_at: datetime


class JobRow(JobOut):
    status: JobStatus
    skip_reason: str | None
    priority: float | None
    remote: bool
    application_id: int | None = None
    is_dream: bool = False


class JobPage(BaseModel):
    total: int
    counts: dict[str, int]
    items: list[JobRow]


class JobDetail(JobRow):
    description: str | None
    apply_url: str | None


class RunOut(ORM):
    id: int
    trigger: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    companies_checked: int
    jobs_seen: int
    jobs_new: int
    jobs_matched: int
    jobs_skipped: int
    apps_queued: int
    ai_requests: int
    matcher: str | None
    errors: list[str] | None
    progress: str | None


class DiscoveryStatus(BaseModel):
    running: bool
    current: RunOut | None
    last: RunOut | None
    next_run_at: datetime | None
    interval_hours: float
    quick_minutes: float | None = None  # how often the sites the app applies to by itself are checked
    ai_configured: bool
    ai_requests_today: int
    ai_daily_limit: int
    ai_exhausted_today: bool
    companies: int
    backlog: int


class EventOut(ORM):
    id: int
    at: datetime
    kind: str
    from_status: str | None
    to_status: str | None
    message: str | None


class QuestionBrief(ORM):
    id: int
    text: str
    status: QuestionStatus


class ApplicationOut(ORM):
    id: int
    status: AppStatus
    submit_mode: SubmitMode
    role_family: str | None
    resume_file: str | None
    notes: str | None
    created_at: datetime
    updated_at: datetime
    submitted_at: datetime | None
    is_dream: bool = False
    fill_method: str = "app"   # app | extension
    job: JobOut


class FilledAnswerOut(ORM):
    position: int
    label: str
    kind: str
    required: bool
    value: str | None
    source: str
    note: str | None


class ApplicationDetail(ApplicationOut):
    events: list[EventOut]
    questions: list[QuestionBrief]
    answers: list[FilledAnswerOut] = []
    allowed_next: list[AppStatus] = []
    has_screenshot: bool = False
    filled_at: datetime | None = None
    apply_supported: bool = True


class ApplyRunOut(ORM):
    id: int
    mode: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    processed: int
    practiced: int
    submitted: int
    paused: int
    failed: int
    errors: list[str] | None
    progress: str | None


class ApplyStatus(BaseModel):
    running: bool
    current: ApplyRunOut | None
    last: ApplyRunOut | None
    batch_size: int
    queued: int
    ready_to_submit: int
    resumes_present: int
    resumes_total: int
    ai_configured: bool
    overnight_at: str | None = None      # "05:00", or None when overnight filling is off
    instant: bool = False                # apply as soon as a job is found
    overnight_next: datetime | None = None  # local time of the next overnight run


class ApplySettingsIn(BaseModel):
    batch_size: int | None = Field(default=None, ge=1, le=50)


class ApplicationPage(BaseModel):
    total: int
    items: list[ApplicationOut]


class StatusUpdate(BaseModel):
    status: AppStatus
    message: str | None = Field(default=None, max_length=2000)


class NoteIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class QuestionOut(ORM):
    id: int
    text: str
    field_type: str
    options: list[str] | None
    answer: str | None
    status: QuestionStatus
    times_used: int
    created_at: datetime
    answered_at: datetime | None
    waiting_applications: int = 0
    companies: list[str] = []


class AnswerIn(BaseModel):
    answer: str = Field(min_length=1, max_length=8000)


class AnswerResult(BaseModel):
    question: QuestionOut
    resumed_application_ids: list[int]


class DayCount(BaseModel):
    date: str
    count: int


class LabelCount(BaseModel):
    key: str
    label: str
    count: int


class Stats(BaseModel):
    total_applications: int
    by_status: dict[str, int]
    needs_you: int
    pending_questions: int
    submitted_total: int
    responses: int
    interviews: int
    offers: int
    response_rate: float | None
    jobs_found: int
    jobs_skipped: int
    per_day: list[DayCount]
    by_family: list[LabelCount]
    by_source: list[LabelCount]
