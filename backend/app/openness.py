"""Is a posting still taking applications, and is it open to someone living where you live?

You asked (2026-12-05) not to be shown jobs whose applications have closed, or that only take people already living
in another city. Each site is asked the way it publishes jobs (public pages only, never logged in): Greenhouse,
Lever, SmartRecruiters and Workday answer "not found" for a closed job; Ashby leaves it out of its board;
LinkedIn and Internshala say so on the page. Sites the app can't ask (Unstop, Wellfound, other pages) are left alone.

check() answers True (open), False (closed) or None (couldn't tell: the job stays). sweep() withdraws closed and
location-locked applications that are still waiting (queued, paused on a question, or filled but not submitted).
"""

from __future__ import annotations

import logging
import os
import re
import time
from datetime import datetime, timedelta
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import filters, tracker
from app.models import Application, AppStatus, Job, JobStatus, utcnow
from app.profile import Profile
from app.sources import USER_AGENT

log = logging.getLogger(__name__)

CLOSED_TEXT = re.compile(
    r"no longer accepting applications|not accepting applications|applications? (?:are |is )?(?:now )?closed|"
    r"this (?:job|position|role|internship|opening|posting) (?:is|has been) (?:closed|filled|expired)|"
    r"(?:job|posting) (?:has )?expired|position (?:has been )?filled|no longer available", re.I)
WAITING = (AppStatus.QUEUED, AppStatus.NEEDS_INPUT, AppStatus.READY_TO_SUBMIT)
SEEN_RECENTLY = timedelta(hours=24)   # the job search saw it in the site's list of open jobs: it's open


class Busy(Exception):
    """The site asked us to slow down (429): stop asking it this round."""


def make_client() -> httpx.Client:
    return httpx.Client(timeout=15, follow_redirects=True, headers={"User-Agent": USER_AGENT})


def _split(job: Job) -> tuple[str, str]:
    a, _, b = (job.external_id or "").partition(":")
    return a, b


def _status(r: httpx.Response) -> bool | None:
    if r.status_code == 429:
        raise Busy(urlparse(str(r.request.url)).netloc)
    if r.status_code in (404, 410):
        return False
    return True if r.status_code == 200 else None


def _workday(job: Job, c: httpx.Client) -> bool | None:
    u = urlparse(job.url or "")
    parts = [p for p in u.path.split("/") if p]
    if "job" not in parts or not u.netloc.endswith("myworkdayjobs.com"):
        return None
    i = parts.index("job")
    site = parts[i - 1]
    rest = "/".join(p for p in parts[i + 1:] if p not in ("apply", "applyManually", "autofillWithResume"))
    tenant = u.netloc.split(".")[0]
    r = c.get(f"https://{u.netloc}/wday/cxs/{tenant}/{site}/job/{rest}", headers={"Accept": "application/json"})
    if r.status_code == 403 and "permission denied" in r.text.lower():
        return False  # what Workday answers for a posting that was taken down (Cisco, State Street: 2026-12-05)
    ok = _status(r)
    if ok and "jobPostingInfo" not in r.text:
        return None
    return ok


def _keka(job: Job, c: httpx.Client) -> bool | None:
    company, jid = _split(job)
    r = c.get(f"https://{company}.keka.com/careers/api/jobs/default/active")
    if _status(r) is not True:
        return None
    return jid in {str(j.get("id")) for j in r.json()}


# How long each Keka company makes you wait after an application before you may send another one, for any of its jobs
# (2026-12-22: "Kindly observe our cooling-off period (minimum 87 days)"). Their form page loads this public setting.
_KEKA_DAYS = {2: 1, 4: 31}   # their units: 2 = days, 4 = months
_KEKA_WAIT: dict[str, tuple[datetime, float]] = {}


def keka_company(job: Job) -> str:
    return _split(job)[0].lower() if job.source == "keka" else ""


def keka_wait_days(company: str, client: httpx.Client | None = None) -> float | None:
    """Days between two applications to this company. None: couldn't tell."""
    if os.environ.get("JOBAPP_OFFLINE") == "1" and not getattr(client, "_test_transport", False):
        return None
    known = _KEKA_WAIT.get(company)
    if known and utcnow() - known[0] < SEEN_RECENTLY:
        return known[1]
    try:
        r = httpx.get if client is None else client.get
        got = r(f"https://{company}.keka.com/careers/duplicatedetectionsettings", timeout=5, headers={"User-Agent": USER_AGENT})
        rule = ((got.json() or {}).get("coolingPeriodSettings") or {}).get("coolingPeriod") or {}
        days = float(rule.get("duration") or 0) * _KEKA_DAYS[rule["unit"]] if rule else 0.0
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
        log.info("Couldn't read %s's waiting period: %s", company, exc)
        return None
    _KEKA_WAIT[company] = (utcnow(), days)
    return days


def keka_blocked(session: Session, companies: set[str], client: httpx.Client | None = None) -> set[str]:
    """Of these Keka companies, the ones that won't take another application from you yet."""
    last: dict[str, datetime] = {}
    for ext, at in session.execute(select(Job.external_id, Application.submitted_at).join(Application.job).where(
            Job.source == "keka", Application.submitted_at.is_not(None))):
        company = (ext or "").partition(":")[0].lower()
        if company in companies:
            last[company] = max(at, last.get(company, at))
    return {c for c, at in last.items() if utcnow() < at + timedelta(days=keka_wait_days(c, client) or 0)}


_ASHBY: dict[str, set[str]] = {}


def _ashby(job: Job, c: httpx.Client) -> bool | None:
    org, jid = _split(job)
    if org not in _ASHBY:
        r = c.get(f"https://api.ashbyhq.com/posting-api/job-board/{org}")
        if _status(r) is not True:
            return None
        _ASHBY[org] = {str(j.get("id")) for j in r.json().get("jobs", [])}
    return jid in _ASHBY[org]


def _page(url: str, c: httpx.Client) -> bool | None:
    r = c.get(url, headers={"Accept": "text/html"})
    ok = _status(r)
    if ok is not True:
        return ok
    return not CLOSED_TEXT.search(r.text[:300000])


def check(job: Job, client: httpx.Client) -> bool | None:
    """True: still open. False: closed. None: couldn't tell (treated as open)."""
    if os.environ.get("JOBAPP_OFFLINE") == "1" and not getattr(client, "_test_transport", False):
        return None  # tests never reach real sites
    try:
        if job.source == "greenhouse":
            token, jid = _split(job)
            return _status(client.get(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs/{jid}"))
        if job.source == "lever":
            company, jid = _split(job)
            return _status(client.get(f"https://api.lever.co/v0/postings/{company}/{jid}"))
        if job.source == "smartrecruiters":
            company, jid = _split(job)
            r = client.get(f"https://api.smartrecruiters.com/v1/companies/{company}/postings/{jid}")
            ok = _status(r)
            return False if ok and r.json().get("active") is False else ok
        if job.source == "ashby":
            return _ashby(job, client)
        if job.source == "keka":
            return _keka(job, client)
        if job.source == "workday":
            return _workday(job, client)
        if job.source == "linkedin":
            return _page(f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job.external_id}", client)
        if job.source == "internshala" and job.url:
            return _page(job.url, client)
    except Busy:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        log.info("Couldn't check %s %s: %s", job.source, job.external_id, exc)
    return None


def _withdraw(session: Session, app: Application, why: str) -> None:
    tracker.set_status(session, app, AppStatus.WITHDRAWN, why[:280])
    app.job.status, app.job.skip_reason = JobStatus.SKIPPED, why[:300]


def sweep(session: Session, profile: Profile, *, client: httpx.Client | None = None, limit: int = 150,
          pause: float = 0.4, statuses: tuple[AppStatus, ...] = WAITING, app_ids: list[int] | None = None) -> dict:
    """Withdraw waiting applications whose posting closed or only takes people living elsewhere.
    Jobs the job search saw in a site's open list in the last 24 hours aren't asked again."""
    stmt = (select(Application).join(Application.job).options(selectinload(Application.job))
            .where(Application.status.in_(statuses)).order_by(Job.priority.desc().nulls_last(), Application.id))
    if app_ids:
        stmt = stmt.where(Application.id.in_(app_ids))
    apps = session.scalars(stmt).all()
    out = {"checked": 0, "closed": 0, "location": 0, "unknown": 0}
    busy: set[str] = set()
    own = client is None
    client = client or make_client()
    fresh = utcnow() - SEEN_RECENTLY
    try:
        for app in apps:
            job = app.job
            locked = filters.location_locked(job.description or "", job.location or "", profile)
            if locked:
                _withdraw(session, app, locked)
                out["location"] += 1
                continue
            if out["checked"] >= limit or job.source in busy or (job.last_seen_at and job.last_seen_at >= fresh):
                continue
            try:
                ok = check(job, client)
            except Busy:
                busy.add(job.source)
                continue
            out["checked"] += 1
            if ok is False:
                _withdraw(session, app, "Applications closed: the posting is no longer open")
                out["closed"] += 1
            elif ok is True:
                job.last_seen_at = utcnow()
            else:
                out["unknown"] += 1
            if pause:
                time.sleep(pause)
        session.commit()
    finally:
        if own:
            client.close()
    return out


def skip_locked_jobs(session: Session, profile: Profile) -> int:
    """Found-but-not-applied jobs (the Jobs page) that only take people living elsewhere: skipped."""
    n = 0
    for job in session.scalars(select(Job).where(Job.status.in_([JobStatus.NEW, JobStatus.MATCHED]),
                                                 Job.description.is_not(None))):
        why = filters.location_locked(job.description or "", job.location or "", profile)
        if why:
            job.status, job.skip_reason = JobStatus.SKIPPED, why[:300]
            n += 1
    session.commit()
    return n
