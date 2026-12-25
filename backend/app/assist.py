"""API for the Chrome extension ("Fill" button in your own Chrome).

The extension reads the form on the page you have open, asks this API what to put in each field, fills it in,
and reports back when you submit. Everything happens in your own browser session, one page at a time, when you click;
only Keka forms (no account) also open and fill by themselves. The app never drives your logged-in accounts.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field as PField, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app import families, openness, tracker
from app.api import get_session, get_settings
from app.apply.answers import SENSITIVE, AnswerEngine, AnswerWriter, JobContext, never_banked, unreadable
from app.apply.fill import choose_option, other_option
from app.apply.formscan import Field, strip_noise
from app.apply.platforms import TAB_SOURCES, apply_url, fill_method
from app.config import Settings
from app.filters import INDIA
from app.matcher import gemini_settings
from app.models import AppSetting, AppStatus, Application, Job, JobStatus, utcnow
from app.profile import Profile, load_profile_with_raw

router = APIRouter(prefix="/api/assist")
EXTENSION_VERSION = "0.5.2"


# ----------------------------------------------------------------------------- page ↔ application matching

def page_ids(url: str) -> dict[str, str]:
    """Job ids a page URL carries, per site."""
    u = urlparse(url)
    host = u.netloc.lower().removeprefix("www.")
    path = u.path
    q = parse_qs(u.query)
    out: dict[str, str] = {}
    if host.endswith("linkedin.com"):
        m = re.search(r"/jobs/view/(?:[^/]*?-)?(\d{6,})", path) or re.search(r"(\d{6,})", (q.get("currentJobId") or [""])[0])
        if m:
            out["linkedin"] = m.group(1)
    elif host.endswith("internshala.com"):
        m = re.search(r"(\d{6,})/?$", path) or re.search(r"/(?:application|apply)/[^/]*?(\d{6,})", path)
        if m:
            out["internshala_tail"] = m.group(1)
    elif host.endswith("wellfound.com") or host.endswith("angel.co"):
        m = re.search(r"/jobs/(\d+)", path) or re.search(r"(\d+)", (q.get("job_listing_id") or [""])[0])
        if m:
            out["wellfound"] = m.group(1)
    elif host.endswith("unstop.com"):
        m = re.search(r"-(\d{5,})/?(?:$|/)", path)
        if m:
            out["unstop"] = m.group(1)
    elif "greenhouse.io" in host:
        m = re.search(r"/([\w-]+)/jobs/(\d+)", path)
        if m:
            out["greenhouse"] = f"{m.group(1)}:{m.group(2)}"
        elif q.get("for") and q.get("token"):
            out["greenhouse"] = f"{q['for'][0]}:{q['token'][0]}"
    elif host == "jobs.lever.co":
        m = re.match(r"/([\w-]+)/([0-9a-f-]{36})", path)
        if m:
            out["lever"] = f"{m.group(1)}:{m.group(2)}"
    elif host == "jobs.ashbyhq.com":
        m = re.match(r"/([\w.-]+)/([0-9a-f-]{36})", path)
        if m:
            out["ashby"] = f"{m.group(1)}:{m.group(2)}"
    elif host.endswith(".keka.com"):
        m = re.match(r"/careers/(?:applyjob|jobdetails)/(\d+)", path)
        if m:
            out["keka"] = f"{host.removesuffix('.keka.com')}:{m.group(1)}"
    elif host.endswith("smartrecruiters.com"):
        m = re.match(r"/([\w.-]+)/(\d{6,})", path)
        if m:
            out["smartrecruiters"] = f"{m.group(1)}:{m.group(2)}"
    elif host.endswith("myworkdayjobs.com"):
        # https://agilonhealth.wd1.myworkdayjobs.com/en-US/External/job/India_Bangalore/Associate-Software-Engineer_R003701-1/apply
        # -> "agilonhealth:R003701-1" (tenant : requisition id), as the job finder stores it
        m = re.search(r"/job/[^/]+/[^/]*_([A-Za-z0-9][A-Za-z0-9-]*)(?:/|$)", path)
        if m:
            out["workday"] = f"{host.split('.')[0]}:{m.group(1)}"
    return out


SITE_SOURCES = {"smartrecruiters.com": "smartrecruiters", "myworkdayjobs.com": "workday", "myworkday.com": "workday",
                "greenhouse.io": "greenhouse", "lever.co": "lever", "ashbyhq.com": "ashby", "linkedin.com": "linkedin",
                "internshala.com": "internshala", "unstop.com": "unstop", "wellfound.com": "wellfound"}


def _words(s: str) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip() + " "


def find_by_title(session: Session, url: str, page_title: str) -> Job | None:
    """Application forms often live at a different address than the job (e.g. SmartRecruiters' 'I'm interested'
    page): fall back to the queued job from the same site whose title is in the page title."""
    host = urlparse(url).netloc.lower()
    source = next((src for dom, src in SITE_SOURCES.items() if host.endswith(dom)), None)
    title = _words(page_title)
    if not source or len(title.strip()) < 4:
        return None
    jobs = session.scalars(select(Job).where(Job.source == source, Job.status == JobStatus.APPLIED)).all()
    hits = [j for j in jobs if len(j.title) >= 4 and _words(j.title) in title]
    if len(hits) > 1:
        hits = [j for j in hits if _words(j.company).strip() and any(w in title for w in _words(j.company).split())] or hits
    return hits[0] if len(hits) == 1 else None


def _norm(url: str) -> str:
    u = urlparse(url)
    return (u.netloc.lower().removeprefix("www.") + u.path.rstrip("/")).lower()


# what an unlabelled control calls itself: logging it as a question would share one answer between unrelated ones
NOT_A_QUESTION = re.compile(r"^\W*(select( one)?|choose|search|required|on|yes|no)?\W*$", re.I)


def _norm_text(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def find_job(session: Session, url: str, page_title: str = "") -> Job | None:
    ids = page_ids(url)
    for source in ("linkedin", "wellfound", "unstop", "greenhouse", "lever", "ashby", "keka", "smartrecruiters", "workday"):
        if source in ids:
            job = session.scalar(select(Job).where(Job.source == source, Job.external_id == ids[source]))
            if job:
                return job
    if "internshala_tail" in ids:
        job = session.scalar(select(Job).where(Job.source == "internshala", Job.url.like(f"%{ids['internshala_tail']}")))
        if job:
            return job
    target = _norm(url)
    for job in session.scalars(select(Job).where(Job.status.in_([JobStatus.APPLIED, JobStatus.MATCHED]))):
        if target and target in {_norm(job.url or ""), _norm(job.apply_url or "")}:
            return job
    return find_by_title(session, url, page_title) if page_title else None


# ----------------------------------------------------------------------------- helpers

def _touch(session: Session) -> None:
    row = session.get(AppSetting, "extension_last_seen")
    now = utcnow().isoformat()
    if row:
        row.value = now
    else:
        session.add(AppSetting(key="extension_last_seen", value=now))


def _writer(request: Request, raw: dict, session: Session) -> AnswerWriter | None:
    cfg = gemini_settings()
    if not cfg["api_key"]:
        return None
    w = getattr(request.app.state, "assist_writer", None)
    if w is None:
        try:
            w = AnswerWriter(raw, session, api_key=cfg["api_key"], model=cfg["model"], daily_limit=cfg["daily_limit"])
        except Exception:  # noqa: BLE001  (no network / bad key): fill without AI
            return None
        request.app.state.assist_writer = w
    w.session = session
    return w


def _family_for(profile: Profile, raw: dict, job: Job | None, page_title: str):  # noqa: ANN202
    """The kind of role this is: decides the resume, and which of your skills go first."""
    keys = [f.key for f in profile.targeting.role_families]
    title = job.title if job else page_title
    key = families.refine(title, job.role_family, keys, job.description or "") if job and job.role_family \
        else families.family_from_title(title, keys)
    fam = profile.family(key) if key else None
    if fam is None:
        low = page_title.lower()
        kw = (raw.get("search") or {}).get("keywords") or {}
        for f in profile.targeting.role_families:
            if any(k.lower() in low for k in kw.get(f.key, [])):
                fam = f
                break
    return fam or (profile.targeting.role_families[0] if profile.targeting.role_families else None)


def daily_limits(raw: dict) -> dict[str, int]:
    return {k: int(v) for k, v in ((raw.get("settings") or {}).get("daily_limits") or {}).items()}


def submitted_today(session: Session) -> dict[str, int]:
    # submitted_at is stored as naive UTC: compare against your local midnight, converted to UTC
    local_midnight = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    start = local_midnight.astimezone(UTC).replace(tzinfo=None)
    rows = session.execute(
        select(Job.source, func.count()).join(Application)
        .where(Application.submitted_at >= start).group_by(Job.source)).all()
    return dict(rows)


# ----------------------------------------------------------------------------- schemas

class FieldIn(BaseModel):
    key: str
    label: str = ""
    kind: str = "text"
    required: bool = False
    id: str | None = None
    name: str | None = None
    options: list[str] = []
    maxlength: int | None = None
    section: str = ""   # heading of the block the field is in ("Previous Education 2"), first 200 characters
    current: str = ""   # what it shows now (e.g. "10th" picked in Education Type), first 200 characters

    @field_validator("section", "current", mode="before")
    @classmethod
    def _shorten(cls, v):  # noqa: ANN001, ANN206
        """A long consent checkbox ("By registering…, you agree…") once failed the whole page: cut, never reject."""
        return (v or "")[:200] if isinstance(v, str) or v is None else v


class AnswersIn(BaseModel):
    url: str = PField(max_length=3000)
    page_title: str = ""
    page_text: str = ""
    fields: list[FieldIn]

    @field_validator("page_title", "page_text", mode="before")
    @classmethod
    def _shorten_text(cls, v, info):  # noqa: ANN001, ANN206
        return (v or "")[: 500 if info.field_name == "page_title" else 20000] if isinstance(v, str) or v is None else v

    @field_validator("fields", mode="before")
    @classmethod
    def _at_most_300(cls, v):  # noqa: ANN001, ANN206
        return v[:300] if isinstance(v, list) else v


class LearnIn(BaseModel):
    application_id: int | None = None
    answers: list[dict[str, str]] = PField(default_factory=list, max_length=100)  # [{label, value}]


class SubmittedIn(BaseModel):
    application_id: int | None = None
    url: str | None = None
    page_title: str | None = None


# ----------------------------------------------------------------------------- endpoints

@router.get("/ping")
def ping(session: Session = Depends(get_session), settings: Settings = Depends(get_settings)) -> dict:
    _touch(session)
    profile, raw = load_profile_with_raw(settings.profile_path)
    # how many entries each "Add" section should get (Workday's Work Experience / Education / Languages)
    blocks = {"work experience": len(raw.get("experience") or []), "education": 1 if raw.get("education") else 0,
              "language": len(raw.get("spoken_languages") or []),
              "website": 1 if (raw.get("identity") or {}).get("links", {}).get("portfolio") else 0}
    return {"ok": True, "version": EXTENSION_VERSION, "blocks": blocks,
            "name": profile.identity.preferred_name or profile.identity.first_name}


@router.post("/match")
def match(body: SubmittedIn, session: Session = Depends(get_session)) -> dict:
    _touch(session)
    job = find_job(session, body.url or "", body.page_title or "")
    if job is None:
        return {"matched": False}
    app = job.application
    return {"matched": True, "job_id": job.id, "application_id": app.id if app else None, "company": job.company,
            "title": job.title, "status": app.status.value if app else job.status.value}


@router.post("/answers")
def answers(body: AnswersIn, request: Request, session: Session = Depends(get_session),
            settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    """What to put in each field of the page you're on. Fields with no answer come back as `unresolved`."""
    _touch(session)
    profile, raw = load_profile_with_raw(settings.profile_path)
    job = find_job(session, body.url, body.page_title or "")
    app = job.application if job else None
    if job:
        ctx = JobContext(job.company, job.title, job.location or "", job.description or "", job.job_type.value,
                         bool(INDIA.search(job.location or "")))
    else:
        text = f"{body.page_title}\n{body.page_text[:3000]}"
        ctx = JobContext(body.page_title.split(" - ")[-1].strip() or "this company", body.page_title, "",
                         body.page_text[:3000], "internship" if re.search(r"\bintern", text, re.I) else "unknown",
                         is_india=bool(INDIA.search(text)) or not re.search(r"united states|\bUSA\b|\bUK\b|europe", text))
    fam = _family_for(profile, raw, job, body.page_title)
    ctx.role_family = fam.key if fam else None
    engine = AnswerEngine(profile, raw, session, ctx, _writer(request, raw, session))
    resume = fam.resume if fam else None
    out, unresolved = [], []
    for x in body.fields:  # Workday shows a question right above its own box: that's the question, not a heading
        if x.section and _norm_text(x.section) == _norm_text(x.label):
            x.section = ""
    engine.see([Field(key=x.key, label=x.label, kind=x.kind, section=x.section, value=x.current) for x in body.fields])
    for fin in body.fields:
        f = Field(key=fin.key, label=fin.label, kind=fin.kind, required=fin.required, id=fin.id, name=fin.name,
                  options=fin.options, maxlength=fin.maxlength, section=fin.section, value=fin.current)
        ans = engine.answer(f)
        if ans is None and f.options and f.kind in ("select", "radio", "combobox", "checkbox_group"):
            ans = engine.ai_choose(f)  # a list nothing you saved or your profile covers: the AI picks what's true
        if ans is None:
            if f.required or f.kind in ("text", "textarea", "select", "radio", "combobox", "checkbox_group"):
                unresolved.append({"key": f.key, "label": f.clean_label, "required": f.required})
            continue
        value = ans.value
        if value == "SKIP":  # deliberately left empty (e.g. job title when you're not employed)
            continue
        if value == "RESUME":
            if not resume or not (settings.resumes_dir / resume).is_file():
                unresolved.append({"key": f.key, "label": f.clean_label or "Resume", "required": f.required})
                continue
            out.append({"key": f.key, "kind": "file", "resume": resume, "source": "resume"})
            continue
        if f.kind in ("select", "radio") and f.options:
            pick = choose_option(f.options, value)
            if pick is None and ans.source != "ai":  # the profile's answer isn't among these options
                alt = engine.other_choice(f, ans)
                pick, ans = (choose_option(f.options, alt.value), alt) if alt else (None, ans)
            if pick is None:
                unresolved.append({"key": f.key, "label": f.clean_label, "required": f.required})
                continue
            value = pick
        elif f.kind == "checkbox_group" and f.options:
            wanted = value if isinstance(value, list) else [v.strip() for v in str(value).split(";")]
            picks = [p for p in (choose_option(f.options, w) for w in wanted) if p]
            if not picks:
                unresolved.append({"key": f.key, "label": f.clean_label, "required": f.required})
                continue
            value = picks
        elif f.kind == "combobox" and f.options:
            # second look: the extension sent the dropdown's real options, so choose among them here
            multi = isinstance(value, dict) and bool(value.get("multi"))
            wants = (value.get("want") or [value.get("type")]) if isinstance(value, dict) else \
                value if isinstance(value, list) else [value]
            if isinstance(value, dict) and value.get("fallback") and not multi:
                other = other_option(f.options) if value["fallback"] == "Other" else value["fallback"]
                wants = [*wants, *([other] if other else [])]  # your college isn't on their list: "Other"
            picks = list(dict.fromkeys(p for p in ((choose_option(f.options, w) for w in wants) if multi
                                                   else [choose_option(f.options, wants)]) if p))
            if not picks and ans.source != "ai":
                alt = engine.other_choice(f, ans)
                if alt:
                    v = alt.value.get("want") if isinstance(alt.value, dict) else alt.value
                    pick = choose_option(f.options, v or [])
                    ans, picks = (alt, [pick]) if pick else (ans, [])
            if not picks:
                unresolved.append({"key": f.key, "label": f.clean_label, "required": f.required})
                continue
            value = {"type": None, "want": picks, "fallback": None, "multi": multi}
        elif f.kind == "combobox":
            if isinstance(value, dict):
                value = {"type": value.get("type"), "want": value.get("want") or [value.get("type")],
                         "fallback": value.get("fallback"), "multi": bool(value.get("multi")), "via": value.get("via"),
                         "also": value.get("also"), "college": value.get("college")}
            else:
                value = {"type": None, "want": value if isinstance(value, list) else [value], "fallback": None}
        elif isinstance(value, list):
            value = value[0] if value else ""
        elif isinstance(value, dict):
            value = (value.get("want") or [value.get("type", "")])[0]
        out.append({"key": f.key, "kind": f.kind, "value": value, "source": ans.source, "note": ans.note})

    if app and unresolved:
        for u in unresolved:
            if u["label"] and not never_banked(u["label"]) and not NOT_A_QUESTION.match(u["label"]) \
                    and not unreadable(u["label"]):
                opts = next((x.options for x in body.fields if x.key == u["key"]), None)
                tracker.ask(session, u["label"], options=opts, application=app)
    return {
        "application_id": app.id if app else None,
        "job": {"company": job.company, "title": job.title} if job else None,
        "answers": out,
        "unresolved": unresolved,
        "ai": engine.ai_calls > 0,
    }


@router.get("/resume/{name}")
def resume(name: str, settings: Settings = Depends(get_settings)):
    profile, _ = load_profile_with_raw(settings.profile_path)
    allowed = {f.resume for f in profile.targeting.role_families}
    if name not in allowed:
        raise HTTPException(404, "Not one of your resumes")
    path = (settings.resumes_dir / name).resolve()
    if not path.is_file() or settings.resumes_dir.resolve() not in path.parents:
        raise HTTPException(404, "Resume file missing")
    return FileResponse(path, media_type="application/pdf", filename=name)


@router.post("/learn")
def learn(body: LearnIn, session: Session = Depends(get_session)) -> dict:
    """Save answers you typed yourself for questions the app didn't know, so next time it does."""
    saved = 0
    for a in body.answers:
        label, value = (a.get("label") or "").strip(), (a.get("value") or "").strip()
        label = strip_noise(label)
        if not label or not value or len(label) > 1000 or SENSITIVE.search(label):
            continue  # IDs, bank details and secrets are never remembered
        if never_banked(label) or unreadable(label):
            continue  # per-company essays, per-country visa answers and "how did you hear" are never reused
        q = tracker.record_question(session, label)
        tracker.answer_question(session, q, value[:8000])
        saved += 1
    return {"saved": saved}


@router.post("/submitted")
def submitted(body: SubmittedIn, session: Session = Depends(get_session),
              settings: Settings = Depends(get_settings)) -> dict:
    """You pressed Submit on the site: record it (creating a tracker entry if the job wasn't known)."""
    _touch(session)
    profile, _ = load_profile_with_raw(settings.profile_path)
    app = session.get(Application, body.application_id) if body.application_id else None
    if app is None and body.url:
        job = find_job(session, body.url, body.page_title or "")
        if job is None:
            host = urlparse(body.url).netloc.lower().removeprefix("www.")
            source = next((s for s in ("linkedin", "internshala", "wellfound", "unstop", "naukri", "greenhouse", "lever",
                                       "ashby", "keka", "workday", "smartrecruiters") if s in host), "other")
            title = (body.page_title or "Application").strip()[:300]
            job, _ = tracker.upsert_job(session, source=source, external_id=None, url=body.url, company=host,
                                        title=title, status=JobStatus.MATCHED)
        app = job.application or tracker.create_application(session, job, profile)
    if app is None:
        raise HTTPException(404, "Couldn't tell which application this was")
    if app.status != AppStatus.SUBMITTED:
        tracker.set_status(session, app, AppStatus.SUBMITTED, "You submitted it (Chrome extension)", force=True)
    return {"application_id": app.id, "status": app.status.value}


@router.post("/debug")
def debug_report(body: dict, settings: Settings = Depends(get_settings)) -> dict:
    """The shape of fields the extension left empty on a Workday page (tags, roles, labels; never values). Kept in
    data/debug/empty-fields.json (the last 10 reports) so a field the app can't fill can be fixed."""
    import json

    folder = Path(settings.data_dir) / "debug"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "empty-fields.json"
    try:
        old = json.loads(path.read_text()) if path.exists() else []
    except ValueError:
        old = []
    entry = {"at": utcnow().isoformat(timespec="seconds"), "url": str(body.get("url", ""))[:300],
             "fields": (body.get("fields") or [])[:40]}
    path.write_text(json.dumps([*old, entry][-10:], indent=1))
    return {"ok": True, "fields": len(entry["fields"])}


def _waiting(session: Session, profile: Profile, raw: dict, skip: str, sources: tuple[str, ...] | None = None,
             limit: int = 1, busy: str = "") -> tuple[list[Application], int]:
    """The best queued jobs you apply to in your own Chrome, within your daily limits: (the first few, how many wait)."""
    limits, done = daily_limits(raw), submitted_today(session)
    skip_ids = {int(x) for x in skip.split(",") if x.isdigit()}
    apps = session.scalars(
        select(Application).join(Application.job).options(selectinload(Application.job))
        .where(Application.status == AppStatus.QUEUED).order_by(Job.priority.desc().nulls_last(), Application.id)
    ).all()
    waiting = [a for a in apps if fill_method(a.job) == "extension" and a.id not in skip_ids
               and (sources is None or a.job.source in sources)]
    # Keka companies that make you wait before a second application, and ones whose form is open in a tab already
    # (`busy`): only one of a company's jobs can usually be applied to, so its best match goes first.
    taken = openness.keka_blocked(session, {openness.keka_company(a.job) for a in waiting} - {""})
    waiting = [a for a in waiting if openness.keka_company(a.job) not in taken]
    taken = {c for c in busy.split(",") if c}
    out: list[Application] = []
    room = {s: n - done.get(s, 0) for s, n in limits.items() if n}
    checks = 0
    for a in waiting:
        if len(out) >= limit:
            break
        if room.get(a.job.source, 1) <= 0 or openness.keka_company(a.job) in taken:
            continue
        # never suggest a posting that closed or only takes people living elsewhere (a few live checks at most)
        if checks < 4 + limit:
            checks += 1
            try:
                openness.sweep(session, profile, app_ids=[a.id], pause=0)
            except Exception:  # noqa: BLE001  (can't tell: suggest it)
                session.rollback()
            if a.status != AppStatus.QUEUED:
                continue
        if a.job.source in room:
            room[a.job.source] -= 1
        if a.job.source == "keka":
            taken.add(openness.keka_company(a.job))
        out.append(a)
    return out, len(waiting)


@router.get("/next")
def next_job(session: Session = Depends(get_session), settings: Settings = Depends(get_settings),
             skip: str = "") -> dict:
    """The best queued job to apply to with the extension, respecting your per-site daily limits."""
    profile, raw = load_profile_with_raw(settings.profile_path)
    base = {"today": submitted_today(session), "limits": daily_limits(raw)}
    found, n = _waiting(session, profile, raw, skip)
    if found:
        a = found[0]
        return {"application_id": a.id, "url": a.job.url, "company": a.job.company, "title": a.job.title,
                "source": a.job.source, "remaining": n, **base}
    return {"application_id": None, "remaining": n, **base,
            "reason": "Daily limits reached for every site with jobs waiting" if n else "Nothing waiting"}


@router.get("/batch")
def batch(session: Session = Depends(get_session), settings: Settings = Depends(get_settings),
          skip: str = "", n: int = 5, source: str = "",
          busy: str = "") -> dict:
    """The next few application forms that need no account (Lever, Ashby, Keka), for the extension to open and fill in
    your own Chrome. It only fills: you check each tab and press Submit. `source`: only that site (Keka forms open by
    themselves). `busy`: Keka companies with a form open already, left out."""
    profile, raw = load_profile_with_raw(settings.profile_path)
    found, waiting = _waiting(session, profile, raw, skip, (source,) if source in TAB_SOURCES else TAB_SOURCES,
                              max(1, min(n, 10)), busy)
    return {"waiting": waiting, "jobs": [
        {"application_id": a.id, "url": apply_url(a.job) or a.job.url, "company": a.job.company, "title": a.job.title,
         "source": a.job.source} for a in found]}


@router.get("/status")
def status(session: Session = Depends(get_session), settings: Settings = Depends(get_settings)) -> dict:
    """For the dashboard: is the extension connected, how many jobs wait for it, today's counts vs limits."""
    _, raw = load_profile_with_raw(settings.profile_path)
    row = session.get(AppSetting, "extension_last_seen")
    apps = session.scalars(select(Application).join(Application.job).options(selectinload(Application.job))
                           .where(Application.status == AppStatus.QUEUED)).all()
    waiting: dict[str, int] = {}
    for a in apps:
        if fill_method(a.job) == "extension":
            waiting[a.job.source] = waiting.get(a.job.source, 0) + 1
    return {"last_seen": row.value if row else None, "waiting": waiting, "today": submitted_today(session),
            "limits": daily_limits(raw), "extension_dir": str(Path(settings.project_root) / "extension")}
