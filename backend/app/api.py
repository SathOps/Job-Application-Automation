"""HTTP API used by the dashboard."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app import tracker
from app.config import Settings
from app.companies import load_companies
from app.matcher import gemini_settings, pacific_day
from app.models import (
    ACTION_STATUSES,
    AiUsage,
    ApplyRun,
    DiscoveryRun,
    SENT_STATUSES,
    AppStatus,
    Application,
    Job,
    JobStatus,
    Question,
    QuestionStatus,
    application_questions,
    utcnow,
)
from app.scheduler import DiscoveryRunner
from app.profile import Profile, ai_safe_view, load_profile_with_raw, readiness, resume_coverage
from app.schemas import (
    AnswerIn,
    AnswerResult,
    ApplicationDetail,
    ApplicationOut,
    ApplicationPage,
    ApplySettingsIn,
    ApplyStatus,
    ApplyRunOut,
    DayCount,
    DiscoveryStatus,
    JobDetail,
    JobPage,
    JobRow,
    LabelCount,
    NoteIn,
    QuestionOut,
    RunOut,
    Stats,
    StatusUpdate,
)

router = APIRouter(prefix="/api")

SOURCE_LABELS = {
    "greenhouse": "Greenhouse",
    "lever": "Lever",
    "ashby": "Ashby",
    "workday": "Workday",
    "career_site": "Company site",
    "linkedin": "LinkedIn",
    "naukri": "Naukri",
    "internshala": "Internshala",
    "unstop": "Unstop",
    "wellfound": "Wellfound",
    "email": "From your inbox",
}


def get_session(request: Request) -> Iterator[Session]:
    session: Session = request.app.state.session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_profile(settings: Settings = Depends(get_settings)) -> Profile:
    try:
        return load_profile_with_raw(settings.profile_path)[0]
    except FileNotFoundError as exc:
        raise HTTPException(500, f"Knowledge base not found at {settings.profile_path}") from exc


def _app_out(app: Application, profile: Profile, model=ApplicationOut):
    from app.apply.platforms import fill_method

    out = model.model_validate(app)
    out.is_dream = profile.is_dream_company(app.job.company)
    out.fill_method = fill_method(app.job)
    if isinstance(out, ApplicationDetail):
        from app.apply.platforms import apply_url

        out.allowed_next = [s for s in AppStatus if s in tracker.ALLOWED_TRANSITIONS[app.status]]
        out.has_screenshot = bool(app.screenshot)
        out.apply_supported = apply_url(app.job) is not None
    return out


def _question_out(q: Question) -> QuestionOut:
    out = QuestionOut.model_validate(q)
    waiting = [a for a in q.applications if a.status == AppStatus.NEEDS_INPUT]
    out.waiting_applications = len(waiting)
    out.companies = sorted({a.job.company for a in q.applications})
    return out


def _load_app(session: Session, app_id: int) -> Application:
    app = session.scalar(
        select(Application)
        .where(Application.id == app_id)
        .options(selectinload(Application.job), selectinload(Application.events),
                 selectinload(Application.questions), selectinload(Application.answers))
    )
    if app is None:
        raise HTTPException(404, "Application not found")
    return app


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/stats", response_model=Stats)
def stats(days: int = Query(30, ge=7, le=365), session: Session = Depends(get_session),
          profile: Profile = Depends(get_profile)) -> Stats:
    by_status = tracker.count_by_status(session)
    total = sum(by_status.values())
    submitted_total = sum(by_status[s.value] for s in SENT_STATUSES)
    responses = by_status["interview"] + by_status["offer"] + by_status["rejected"]

    # your days, not UTC's: one sent at 00:03 counts for the new day (times are stored as naive UTC)
    start = (datetime.now() - timedelta(days=days - 1)).date()
    sent = session.scalars(select(Application.submitted_at).where(
        Application.submitted_at >= utcnow() - timedelta(days=days + 1)))
    per_day_map = Counter(at.replace(tzinfo=UTC).astimezone().date().isoformat() for at in sent)
    per_day = [
        DayCount(date=(start + timedelta(days=i)).isoformat(),
                 count=per_day_map.get((start + timedelta(days=i)).isoformat(), 0))
        for i in range(days)
    ]

    fam_rows = dict(session.execute(
        select(Application.role_family, func.count()).group_by(Application.role_family)).all())
    by_family = [LabelCount(key=f.key, label=f.label, count=fam_rows.get(f.key, 0))
                 for f in profile.targeting.role_families]
    src_rows = session.execute(
        select(Job.source, func.count()).join(Application).group_by(Job.source)
        .order_by(func.count().desc())).all()
    by_source = [LabelCount(key=s, label=SOURCE_LABELS.get(s, s.title()), count=n) for s, n in src_rows]

    jobs_found = session.scalar(select(func.count()).select_from(Job)) or 0
    jobs_skipped = session.scalar(select(func.count()).select_from(Job).where(Job.status == JobStatus.SKIPPED)) or 0
    pending_q = session.scalar(
        select(func.count()).select_from(Question).where(Question.status == QuestionStatus.PENDING, still_wanted())) or 0

    return Stats(
        total_applications=total,
        by_status=by_status,
        needs_you=sum(by_status[s.value] for s in ACTION_STATUSES),
        pending_questions=pending_q,
        submitted_total=submitted_total,
        responses=responses,
        interviews=by_status["interview"],
        offers=by_status["offer"],
        response_rate=(responses / submitted_total) if submitted_total else None,
        jobs_found=jobs_found,
        jobs_skipped=jobs_skipped,
        per_day=per_day,
        by_family=by_family,
        by_source=by_source,
    )


@router.get("/applications", response_model=ApplicationPage)
def list_applications(
    status: list[AppStatus] | None = Query(None),
    family: str | None = None,
    source: str | None = None,
    q: str | None = Query(None, max_length=200),
    sort: Literal["updated", "submitted", "company", "score", "priority"] = "updated",
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    session: Session = Depends(get_session),
    profile: Profile = Depends(get_profile),
) -> ApplicationPage:
    stmt = select(Application).join(Application.job).options(selectinload(Application.job))
    if status:
        stmt = stmt.where(Application.status.in_(status))
    if family:
        stmt = stmt.where(Application.role_family == family)
    if source:
        stmt = stmt.where(Job.source == source)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Job.company.ilike(like), Job.title.ilike(like), Job.location.ilike(like)))
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    order = {
        "updated": Application.updated_at.desc(),
        "submitted": Application.submitted_at.desc().nulls_last(),
        "company": Job.company.asc(),
        "score": Job.match_score.desc().nulls_last(),
        "priority": Job.priority.desc().nulls_last(),
    }[sort]
    rows = session.scalars(stmt.order_by(order, Application.id.desc()).limit(limit).offset(offset)).all()
    return ApplicationPage(total=total, items=[_app_out(a, profile) for a in rows])


@router.get("/applications/{app_id}", response_model=ApplicationDetail)
def get_application(app_id: int, session: Session = Depends(get_session),
                    profile: Profile = Depends(get_profile)) -> ApplicationDetail:
    return _app_out(_load_app(session, app_id), profile, ApplicationDetail)


@router.patch("/applications/{app_id}/status", response_model=ApplicationDetail)
def update_status(app_id: int, body: StatusUpdate, session: Session = Depends(get_session),
                  profile: Profile = Depends(get_profile)) -> ApplicationDetail:
    app = _load_app(session, app_id)
    try:
        tracker.set_status(session, app, body.status, body.message or "Changed from the dashboard")
    except tracker.TransitionError as exc:
        raise HTTPException(409, str(exc)) from exc
    return _app_out(app, profile, ApplicationDetail)


@router.post("/applications/{app_id}/notes", response_model=ApplicationDetail)
def add_note(app_id: int, body: NoteIn, session: Session = Depends(get_session),
             profile: Profile = Depends(get_profile)) -> ApplicationDetail:
    app = _load_app(session, app_id)
    tracker.add_note(session, app, body.message.strip())
    return _app_out(app, profile, ApplicationDetail)


@router.get("/queue", response_model=list[ApplicationOut])
def needs_you(session: Session = Depends(get_session), profile: Profile = Depends(get_profile)):
    rows = session.scalars(
        select(Application).join(Application.job).options(selectinload(Application.job))
        .where(Application.status.in_(ACTION_STATUSES))
        .order_by(Application.updated_at.asc())
    ).all()
    return [_app_out(a, profile) for a in rows]


def still_wanted():
    """A question is worth asking unless every application it came from was withdrawn (e.g. a company you dropped)."""
    linked = exists().where(application_questions.c.question_id == Question.id)
    live = (exists().where(application_questions.c.question_id == Question.id)
            .where(application_questions.c.application_id == Application.id)
            .where(Application.status != AppStatus.WITHDRAWN))
    return or_(~linked, live)


@router.get("/questions", response_model=list[QuestionOut])
def list_questions(status: Literal["pending", "answered", "all"] = "pending",
                   session: Session = Depends(get_session)) -> list[QuestionOut]:
    stmt = select(Question).options(selectinload(Question.applications).selectinload(Application.job))
    if status != "all":
        stmt = stmt.where(Question.status == QuestionStatus(status))
    if status == "pending":
        stmt = stmt.where(still_wanted())
    stmt = stmt.order_by(Question.created_at.desc())
    return [_question_out(q) for q in session.scalars(stmt).all()]


@router.post("/questions/{question_id}/answer", response_model=AnswerResult)
def answer_question(question_id: int, body: AnswerIn, session: Session = Depends(get_session)) -> AnswerResult:
    q = session.get(Question, question_id)
    if q is None:
        raise HTTPException(404, "Question not found")
    resumed = tracker.answer_question(session, q, body.answer)
    return AnswerResult(question=_question_out(q), resumed_application_ids=[a.id for a in resumed])


@router.post("/questions/{question_id}/skip")
def skip_question(question_id: int, session: Session = Depends(get_session)) -> dict:
    """A question you won't answer (e.g. "Describe your MS program" when you're doing a B.Tech): the applications
    waiting on it are withdrawn and the question is removed."""
    q = session.get(Question, question_id)
    if q is None:
        raise HTTPException(404, "Question not found")
    withdrawn = []
    for app in list(q.applications):
        if app.status == AppStatus.NEEDS_INPUT:
            tracker.set_status(session, app, AppStatus.WITHDRAWN, f"Skipped: you chose not to answer “{q.text[:80]}”")
            withdrawn.append(app.id)
    q.applications.clear()
    session.delete(q)
    session.commit()
    return {"withdrawn_application_ids": withdrawn}


def _work_auth_summary(profile) -> list[dict]:  # noqa: ANN001
    """How sponsorship / visa questions are answered, per country (from profile.yaml work_authorization)."""
    from app.filters import needs_sponsorship, needs_visa

    return [{"country": c if c != "other" else "Other countries", "sponsorship": needs_sponsorship(profile, c),
             "visa": needs_visa(profile, c)} for c in ("India", "United States", "other")]


@router.get("/profile/summary")
def profile_summary(settings: Settings = Depends(get_settings)) -> dict:
    profile, raw = load_profile_with_raw(settings.profile_path)
    ident = profile.identity
    edu = (raw.get("education") or [{}])[0]
    return {
        "name": ident.full_name,
        "preferred_name": ident.preferred_name or ident.first_name,
        "email": ident.email,
        "location": ", ".join(p for p in (ident.city, ident.state, ident.country) if p),
        "education": {"degree": edu.get("short") or edu.get("degree"), "institution": edu.get("institution"),
                      "end": edu.get("end"), "cgpa": edu.get("cgpa")},
        "links": ident.links.model_dump(exclude_none=True),
        "counts": {
            "experience": len(raw.get("experience") or []),
            "projects": len(raw.get("projects") or []),
            "certifications": len(((raw.get("achievements") or {}).get("certifications")) or []),
        },
        "targeting": profile.targeting.model_dump(exclude={"role_families"}),
        "work_authorization": _work_auth_summary(profile),
        "settings": profile.settings.model_dump(),
        "resumes": resume_coverage(profile, settings.resumes_dir),
        "readiness": readiness(profile, raw, settings.resumes_dir),
        "private_fields": profile.private,
        "profile_path": str(settings.profile_path),
    }


@router.get("/profile/ai-view")
def profile_ai_view(settings: Settings = Depends(get_settings)) -> dict:
    """Exactly what the AI is allowed to see: the profile with every private field removed."""
    _, raw = load_profile_with_raw(settings.profile_path)
    return ai_safe_view(raw)


# ----------------------------------------------------------------------------- jobs found & the job finder

def _job_row(job: Job, profile: Profile, model=None):
    from app.schemas import JobRow

    out = (model or JobRow).model_validate(job)
    out.application_id = job.application.id if job.application else None
    out.is_dream = profile.is_dream_company(job.company)
    return out


@router.get("/jobs", response_model=JobPage)
def list_jobs(
    status: Literal["matched", "skipped", "new", "applied", "all"] = "matched",
    family: str | None = None,
    q: str | None = Query(None, max_length=200),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    session: Session = Depends(get_session),
    profile: Profile = Depends(get_profile),
) -> JobPage:
    stmt = select(Job).options(selectinload(Job.application))
    if status != "all":
        stmt = stmt.where(Job.status == JobStatus(status))
    if family:
        stmt = stmt.where(Job.role_family == family)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Job.company.ilike(like), Job.title.ilike(like), Job.location.ilike(like),
                              Job.skip_reason.ilike(like)))
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    order = (Job.priority.desc().nulls_last(), Job.match_score.desc().nulls_last()) if status in ("matched", "applied") \
        else (Job.discovered_at.desc(),)
    rows = session.scalars(stmt.order_by(*order, Job.id.desc()).limit(limit).offset(offset)).all()
    counts = {s.value: 0 for s in JobStatus}
    counts.update({s.value: n for s, n in session.execute(select(Job.status, func.count()).group_by(Job.status))})
    return JobPage(total=total, counts=counts, items=[_job_row(j, profile) for j in rows])


@router.get("/jobs/{job_id}", response_model=JobDetail)
def get_job(job_id: int, session: Session = Depends(get_session), profile: Profile = Depends(get_profile)):
    job = session.get(Job, job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    return _job_row(job, profile, JobDetail)


@router.post("/jobs/{job_id}/queue", response_model=ApplicationOut)
def queue_job(job_id: int, session: Session = Depends(get_session), profile: Profile = Depends(get_profile)):
    job = session.get(Job, job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    if job.application is not None:
        return _app_out(job.application, profile)
    if not job.role_family:
        raise HTTPException(409, "This job has no role family yet, so the app doesn't know which resume to use")
    try:
        app = tracker.create_application(session, job, profile)
    except tracker.TransitionError as exc:
        raise HTTPException(409, str(exc)) from exc
    tracker.add_note(session, app, "Queued by you from the Jobs page")
    return _app_out(app, profile)


@router.post("/jobs/{job_id}/skip", response_model=JobRow)
def skip_job(job_id: int, session: Session = Depends(get_session), profile: Profile = Depends(get_profile)):
    job = session.get(Job, job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    if job.application is not None:
        raise HTTPException(409, "Already queued; withdraw the application instead")
    job.status, job.skip_reason = JobStatus.SKIPPED, "Skipped by you"
    session.flush()
    return _job_row(job, profile)


def _runner(request: Request) -> DiscoveryRunner:
    return request.app.state.runner


@router.post("/discovery/run", status_code=202)
def start_discovery(request: Request) -> dict:
    run_id = _runner(request).start("manual")
    if run_id is None:
        raise HTTPException(409, "The job finder is already running")
    return {"run_id": run_id}


@router.get("/discovery/runs", response_model=list[RunOut])
def list_runs(limit: int = Query(10, ge=1, le=100), session: Session = Depends(get_session)):
    return session.scalars(select(DiscoveryRun).order_by(DiscoveryRun.started_at.desc()).limit(limit)).all()


@router.get("/discovery/status", response_model=DiscoveryStatus)
def discovery_status(request: Request, session: Session = Depends(get_session),
                     settings: Settings = Depends(get_settings)) -> DiscoveryStatus:
    runner = _runner(request)
    current = session.get(DiscoveryRun, runner.running_id) if runner.running_id else None
    last = session.scalar(select(DiscoveryRun).where(DiscoveryRun.status != "running")
                          .order_by(DiscoveryRun.started_at.desc()).limit(1))
    cfg = gemini_settings()
    usage = session.get(AiUsage, pacific_day())
    backlog = session.scalar(select(func.count()).select_from(Job).where(Job.status == JobStatus.MATCHED)) or 0
    return DiscoveryStatus(
        running=current is not None,
        current=current,
        last=last,
        next_run_at=None if current else runner.next_run_at(),
        interval_hours=runner.interval().total_seconds() / 3600,
        quick_minutes=runner.quick_minutes(),
        ai_configured=bool(cfg["api_key"]),
        ai_requests_today=usage.requests if usage else 0,
        ai_daily_limit=cfg["daily_limit"],
        ai_exhausted_today=bool(usage and usage.exhausted),
        companies=len([b for b in load_companies(settings.companies_path) if b.enabled]),
        backlog=backlog,
    )


@router.get("/companies")
def list_company_boards(session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    boards = load_companies(settings.companies_path)
    counts = dict(session.execute(
        select(Job.company, func.count()).where(Job.status.in_([JobStatus.MATCHED, JobStatus.APPLIED]))
        .group_by(Job.company)).all())
    return [{"name": b.name, "ats": b.ats, "enabled": b.enabled, "matched": counts.get(b.name, 0)} for b in boards]


# ----------------------------------------------------------------------------- the form filler (never submits)

from app.apply.platforms import APP_SOURCES  # noqa: E402


def _apply_runner(request: Request):
    return request.app.state.apply_runner


@router.get("/apply/status", response_model=ApplyStatus)
def apply_status(request: Request, session: Session = Depends(get_session),
                 settings: Settings = Depends(get_settings)) -> ApplyStatus:
    from app.apply.runner import get_setting

    runner = _apply_runner(request)
    current = session.get(ApplyRun, runner.running_id) if runner.running_id else None
    last = session.scalar(select(ApplyRun).where(ApplyRun.status != "running").order_by(ApplyRun.started_at.desc()).limit(1))
    profile = load_profile_with_raw(settings.profile_path)[0]
    cov = resume_coverage(profile, settings.resumes_dir)
    count = lambda st: session.scalar(select(func.count()).select_from(Application).where(Application.status == st)) or 0  # noqa: E731
    return ApplyStatus(
        running=current is not None, current=current, last=last,
        batch_size=int(get_setting(session, "apply_batch_size")),
        queued=session.scalar(select(func.count()).select_from(Application).join(Application.job).where(
            Application.status == AppStatus.QUEUED, Job.source.in_(APP_SOURCES))) or 0,
        ready_to_submit=count(AppStatus.READY_TO_SUBMIT),
        resumes_present=sum(1 for r in cov if r["present"]), resumes_total=len(cov),
        ai_configured=bool(gemini_settings()["api_key"]),
        overnight_at=at.strftime("%H:%M") if (at := request.app.state.overnight.fill_at()) else None,
        overnight_next=request.app.state.overnight.next_run(),
        instant=request.app.state.instant.on(),
    )


@router.put("/apply/settings", response_model=ApplyStatus)
def update_apply_settings(body: ApplySettingsIn, request: Request, session: Session = Depends(get_session),
                          settings: Settings = Depends(get_settings)) -> ApplyStatus:
    from app.apply.runner import set_setting

    if body.batch_size:
        set_setting(session, "apply_batch_size", str(body.batch_size))
    session.flush()
    return apply_status(request, session, settings)


@router.post("/apply/run", status_code=202)
def start_fill(request: Request, app_id: int | None = None) -> dict:
    """Open Chrome and fill queued forms (or one application). Forms are left open for you to submit."""
    run_id = _apply_runner(request).start([app_id] if app_id else None)
    if run_id is None:
        raise HTTPException(409, "Chrome is already open filling forms; close that window first")
    return {"run_id": run_id}


@router.post("/apply/stop", status_code=202)
def stop_fill(request: Request) -> dict:
    """Stop watching the open Chrome window (it closes; forms you haven't submitted stay 'ready to submit')."""
    _apply_runner(request).stop_watching()
    return {"stopping": True}


@router.get("/apply/runs", response_model=list[ApplyRunOut])
def list_apply_runs(limit: int = Query(10, ge=1, le=100), session: Session = Depends(get_session)):
    return session.scalars(select(ApplyRun).order_by(ApplyRun.started_at.desc()).limit(limit)).all()


@router.post("/applications/{app_id}/refill", response_model=ApplicationDetail)
def refill_application(app_id: int, session: Session = Depends(get_session),
                       profile: Profile = Depends(get_profile)) -> ApplicationDetail:
    """Put a filled (or practiced) application back in the queue, e.g. its Chrome tab was closed before you submitted."""
    app = _load_app(session, app_id)
    if app.status not in (AppStatus.READY_TO_SUBMIT, AppStatus.PRACTICED, AppStatus.FAILED):
        raise HTTPException(409, "Only filled, practiced or failed applications can be filled again")
    tracker.set_status(session, app, AppStatus.QUEUED, "Back in the queue to be filled again")
    return _app_out(app, profile, ApplicationDetail)


@router.get("/applications/{app_id}/screenshot", include_in_schema=False)
def application_screenshot(app_id: int, session: Session = Depends(get_session),
                           settings: Settings = Depends(get_settings)):
    from fastapi.responses import FileResponse

    from app.apply.runner import screenshot_path

    app = session.get(Application, app_id)
    path = screenshot_path(settings, app) if app else None
    if path is None:
        raise HTTPException(404, "No screenshot yet")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "no-store"})
