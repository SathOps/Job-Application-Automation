"""The job finder: checks every company board, filters, matches, and queues the best jobs.

    uv run python -m app.discovery          # one run from the terminal
"""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app import families, filters, tracker
from app.apply.platforms import APP_SOURCES
from app.companies import CompanyBoard, load_companies
from app.config import Settings
from app.matcher import GeminiMatcher, KeywordMatcher, MatchInput, Matcher, QuotaExhausted, gemini_settings
from app.models import DiscoveryRun, Job, JobStatus, JobType, utcnow
from app.profile import Profile, load_profile_with_raw
from app.sources import RateLimited, RawJob, get_source, make_client
from app.sources.jobboards import BOARDS, NEEDS_DETAIL, BoardBlocked, Budget, SearchPlan

log = logging.getLogger(__name__)
MAX_ERRORS = 50
QUICK = "quick"  # the search between full ones: only sites the app applies to by itself


@dataclass
class _Ctx:
    session: Session
    run: DiscoveryRun
    profile: Profile
    on_progress: Callable[[str], None] | None = None

    def progress(self, msg: str) -> None:
        self.run.progress = msg[:300]
        self.session.commit()
        if self.on_progress:
            self.on_progress(msg)

    def error(self, msg: str) -> None:
        errs = list(self.run.errors or [])
        if len(errs) < MAX_ERRORS:
            errs.append(msg[:300])
        self.run.errors = errs


def build_matcher(profile: Profile, raw: dict, session: Session) -> Matcher:
    cfg = gemini_settings()
    if cfg["api_key"]:
        try:
            return GeminiMatcher(profile, raw, session, api_key=cfg["api_key"], model=cfg["model"],
                                 daily_limit=cfg["daily_limit"], rpm=cfg["rpm"])
        except Exception as exc:  # noqa: BLE001  (bad key, no network…): fall back rather than fail the run
            log.warning("Gemini unavailable, using keyword matching: %s", exc)
    return KeywordMatcher(profile)


def _store_new(ctx: _Ctx, company: str, raw: RawJob, status: JobStatus, reason: str | None,
               job_type: JobType = JobType.UNKNOWN) -> Job:
    job = Job(
        source=raw.source, external_id=raw.external_id, url=raw.url or raw.apply_url or "", apply_url=raw.apply_url,
        company=company[:200], title=raw.title[:300], location=(raw.location or None) and raw.location[:300],
        remote=raw.remote, job_type=job_type, compensation=raw.compensation,
        description=raw.description if status == JobStatus.NEW else None,
        status=status, skip_reason=reason, posted_at=raw.posted_at, discovered_at=utcnow(),
        last_seen_at=utcnow(), run_id=ctx.run.id,
    )
    ctx.session.add(job)
    return job


SENIOR_LEVELS = {"mid-senior level", "director", "executive"}


def process_raws(ctx: _Ctx, source_name: str, raws: list[RawJob], fill_detail, *,  # noqa: ANN001
                 company: str | None = None, precheck_location: bool = True) -> None:
    """Dedupe, filter, fetch details for survivors and store. `fill_detail(raw) -> raw` may raise."""
    if not raws:
        return
    ids = [r.external_id for r in raws]
    known = {
        j.external_id: j
        for j in ctx.session.scalars(select(Job).where(Job.source == source_name, Job.external_id.in_(ids)))
    }
    now = utcnow()
    for raw in raws:
        ctx.run.jobs_seen += 1
        if raw.external_id in known:
            known[raw.external_id].last_seen_at = now
            continue
        ctx.run.jobs_new += 1
        name = company or raw.company
        reason = filters.check_title(raw.title, ctx.profile) or filters.mass_listing(raw.location, source_name)
        if reason is None and precheck_location:
            loc = filters.check_location(raw.location, raw.remote, ctx.profile)
            reason = None if loc.ok else loc.reason
        if reason is None and raw.compensation:  # listed pay too low: no need to load the details
            reason = filters.pay_too_low(raw.compensation, filters.job_type_for(raw.title, raw.employment_type),
                                         ctx.profile)
        if reason:
            _store_new(ctx, name, raw, JobStatus.SKIPPED, reason, filters.job_type_for(raw.title, raw.employment_type))
            ctx.run.jobs_skipped += 1
            continue
        ctx.session.commit()  # don't hold the database while the site answers: forms may be filling at the same time
        try:
            raw = fill_detail(raw)
        except BoardBlocked:
            raise
        except (httpx.HTTPError, RateLimited) as exc:
            ctx.error(f"{name}: couldn't load '{raw.title}' ({exc})")
            continue  # not stored, so it's retried next run
        if (raw.extra.get("seniority") or "").lower() in SENIOR_LEVELS:
            _store_new(ctx, name, raw, JobStatus.SKIPPED, "Senior / experienced role", JobType.FULL_TIME)
            ctx.run.jobs_skipped += 1
            continue
        v = filters.check_full(raw.title, raw.location, raw.remote, raw.description or "", raw.compensation,
                               raw.employment_type, ctx.profile)
        if not v.ok:
            _store_new(ctx, name, raw, JobStatus.SKIPPED, v.reason, v.job_type)
            ctx.run.jobs_skipped += 1
        else:
            _store_new(ctx, name, raw, JobStatus.NEW, None, v.job_type)
        ctx.session.commit()
    ctx.session.commit()


def scan_board(ctx: _Ctx, board: CompanyBoard, client: httpx.Client, raws: list[RawJob] | None = None) -> None:
    source = get_source(board.ats)
    if raws is None:
        raws = source.list_jobs(board, client)
    ctx.run.companies_checked += 1
    process_raws(ctx, source.name, raws, lambda raw: source.fill_detail(raw, board, client), company=board.name,
                 precheck_location=board.ats != "workday")


def scan_boards(ctx: _Ctx, boards: list[CompanyBoard], client: httpx.Client, done: int, total: int,
                at_once: int = 2) -> None:
    """Check company boards: their job lists are loaded two at a time (12 at once made Greenhouse answer
    "too many requests" on 2026-12-19), then filtered one by one."""
    def load(board: CompanyBoard):  # noqa: ANN202
        try:
            return get_source(board.ats).list_jobs(board, client)
        except (httpx.HTTPError, RateLimited, ValueError, KeyError, TypeError) as exc:
            return exc

    with ThreadPoolExecutor(at_once) as pool:
        for i in range(0, len(boards), 8):  # in small groups, so thousands of descriptions don't pile up
            part = boards[i:i + 8]
            for n, (board, raws) in enumerate(zip(part, pool.map(load, part), strict=True), i + 1):
                ctx.progress(f"Checking {board.name} ({done + n}/{total})")
                try:
                    if isinstance(raws, Exception):
                        raise raws
                    scan_board(ctx, board, client, raws)
                except (httpx.HTTPError, RateLimited, ValueError, KeyError, TypeError) as exc:
                    ctx.session.rollback()
                    ctx.error(f"{board.name}: {exc}")
                    ctx.session.commit()


def search_plan(profile: Profile, raw_profile: dict) -> SearchPlan:
    cfg = raw_profile.get("search") or {}
    return SearchPlan(keywords=cfg.get("keywords") or {}, internshala_categories=cfg.get("internshala_categories") or {},
                      families=[f.key for f in profile.targeting.role_families],
                      focus_families=list(profile.targeting.focus_families),
                      focus_locations=list(profile.targeting.focus_locations),
                      max_requests=int(cfg.get("max_requests_per_board", 30)),
                      budgets={k: int(v) for k, v in (cfg.get("requests_per_board") or {}).items()},
                      pauses={k: float(v) for k, v in (cfg.get("seconds_between_requests") or {}).items()})


def scan_jobboard(ctx: _Ctx, name: str, plan: SearchPlan, client: httpx.Client) -> None:
    """Search one job board's public pages. Stops quietly for this run if the site starts refusing."""
    board = BOARDS[name]
    budget = Budget(left=plan.budgets.get(name, plan.max_requests), pause=plan.pauses.get(name, 2.5))
    try:
        raws = board.search(plan, client, budget)
        ctx.run.companies_checked += 1
        detail = (lambda raw: board.fill_detail(raw, client, budget)) if name in NEEDS_DETAIL else (lambda raw: raw)
        process_raws(ctx, name, raws, detail)
    except BoardBlocked as exc:
        ctx.session.commit()
        ctx.error(f"{name.title()}: stopped early for this search ({exc}); the rest is picked up next time")


def in_focus_location(loc: filters.Verdict, profile: Profile) -> bool:
    prefs = [p.lower() for p in profile.targeting.locations]
    ranks = {prefs.index(f.lower()) for f in profile.targeting.focus_locations if f.lower() in prefs}
    return loc.ok and loc.location_rank in ranks


COMPANY_SITES = ("greenhouse", "lever", "ashby", "keka", "smartrecruiters", "workday")
DEFAULT_SOURCE_BOOST = {"company_career_sites": 0.6, "wellfound": 0.15, "linkedin": 0.15, "unstop": 0.05,
                        "internshala": 0.0}


def source_boost(source: str | None, profile: Profile) -> float:
    table = {**DEFAULT_SOURCE_BOOST, **(profile.targeting.source_boost or {})}
    key = "company_career_sites" if source in COMPANY_SITES else (source or "")
    return float(table.get(key, 0.0))


def job_priority(score: float, loc: filters.Verdict, profile: Profile, company: str,
                 family: str | None = None, source: str | None = None) -> float:
    """Queue order. Jobs ranked above 'Abroad' in your locations form a tier that always comes first.
    Within a tier: your focus roles (AI / agentic AI / ML) come first, then company career sites over job boards,
    then your focus city (Hyderabad), then match score, role-family ranking, location rank and dream companies."""
    prefs = [p.lower() for p in profile.targeting.locations]
    abroad_rank = prefs.index("abroad") if "abroad" in prefs else None
    home_tier = 1.0 if loc.ok and (abroad_rank is None or loc.location_rank < abroad_rank) else 0.0
    dream = 0.15 if profile.is_dream_company(company) else 0.0
    keys = [f.key for f in profile.targeting.role_families]
    fam = (1 - keys.index(family) / len(keys)) if family in keys else 0.0
    focus_fam = 0.6 if family and family in profile.targeting.focus_families else 0.0
    focus_loc = 0.35 if in_focus_location(loc, profile) else 0.0
    return round(home_tier + focus_fam + source_boost(source, profile) + focus_loc + 0.4 * score + 0.15 * fam
                 + 0.1 * (loc.location_score if loc.ok else 0) + dream, 4)


def rerank(session: Session, profile: Profile) -> None:
    """Recompute queue order for waiting jobs, so changes to your focus apply to jobs already found."""
    for job in session.scalars(select(Job).where(Job.status.in_((JobStatus.MATCHED, JobStatus.APPLIED)))):
        if job.match_score is None:
            continue
        loc = filters.check_location(job.location or "", job.remote, profile)
        job.priority = job_priority(job.match_score, loc, profile, job.company, job.role_family, job.source)


def match_new_jobs(ctx: _Ctx, matcher: Matcher) -> None:
    pending = list(ctx.session.scalars(select(Job).where(Job.status == JobStatus.NEW).order_by(Job.discovered_at)))
    if not pending:
        return
    ctx.run.matcher = getattr(matcher, "name", "keywords")
    by_id = {j.id: j for j in pending}
    inputs = [MatchInput(ref=j.id, title=j.title, company=j.company, location=j.location or "",
                         job_type=j.job_type.value, description=j.description or "") for j in pending]
    offline = isinstance(matcher, KeywordMatcher)
    chunk = 24
    for i in range(0, len(inputs), chunk):
        part = inputs[i:i + chunk]
        ctx.progress(f"Matching jobs {i + 1}–{i + len(part)} of {len(inputs)} ({ctx.run.matcher})")
        try:
            results = matcher.match(part)
        except QuotaExhausted:
            ctx.error("Gemini's free daily quota is used up; the remaining jobs will be matched on the next run")
            break
        except Exception as exc:  # noqa: BLE001
            ctx.error(f"Matching failed: {exc}")
            break
        finally:
            ctx.run.ai_requests = getattr(matcher, "requests_made", 0)
        for r in results:
            job = by_id[r.ref]
            # the title decides when it clearly names the role (the AI over-used your top family, Agentic AI)
            r.role_family = families.refine(job.title, r.role_family,
                                            [f.key for f in ctx.profile.targeting.role_families], job.description or "")
            job.role_family = r.role_family
            job.match_score = r.score
            job.match_reason = r.reason
            loc = filters.check_location(job.location or "", job.remote, ctx.profile)
            if r.sponsorship == "no" and not loc.is_india and \
                    filters.needs_sponsorship(ctx.profile, filters.country_of(job.location or "")):
                job.status, job.skip_reason = JobStatus.SKIPPED, "Abroad and the posting can't sponsor a visa"
            elif r.role_family is None:
                job.status, job.skip_reason = JobStatus.SKIPPED, "Not one of your role families"
            elif weak := families.weak_fit(job.title, r.role_family, r.score, job.company, ctx.profile, offline):
                job.status, job.skip_reason = JobStatus.SKIPPED, weak
            else:
                job.status = JobStatus.MATCHED
                job.priority = job_priority(r.score, loc, ctx.profile, job.company, r.role_family, job.source)
            if job.status == JobStatus.MATCHED:
                ctx.run.jobs_matched += 1
            else:
                ctx.run.jobs_skipped += 1
        ctx.session.commit()


def role_key(company: str, title: str) -> str:
    """Same role posted in several cities -> same key ('Intern (2027) - London' == 'Intern (2027) - Berlin')."""
    t = re.sub(r"\([^)]*\)", " ", title.lower())
    t = re.split(r"\s[-–|,]\s", t)[0]
    t = re.sub(r"\b20\d\d\b|\b(?:start|summer|winter|fall|spring)\b", " ", t)
    t = re.sub(r"[^a-z0-9]+", " ", t).strip()
    return f"{company.lower()}::{t}"


def off_role(job: Job, profile: Profile) -> str | None:
    """Why a job already found isn't one to apply to (None when it is)."""
    why = filters.check_title(job.title, profile)
    if why or job.match_score is None:
        return why
    return families.weak_fit(job.title, job.role_family, job.match_score, job.company, profile,
                             offline=(job.match_reason or "").startswith("Keyword match"))


def queue_best(ctx: _Ctx, sources: tuple[str, ...] | None = None) -> None:
    """Queue the best matches. With `sources`, only jobs from those sites (the ones the app applies to by itself)."""
    settings = ctx.profile.settings
    limit = settings.auto_queue_per_run
    if limit <= 0:
        return
    if sources and settings.apply_as_found:
        limit = max(limit, settings.auto_apply_per_run)
    before = ctx.run.apps_queued
    rerank(ctx.session, ctx.profile)
    focus = set(ctx.profile.targeting.focus_families)
    share = ctx.profile.targeting.other_roles_share if focus else 1.0
    other_cap = round(limit * max(0.0, min(1.0, share)))
    others = 0
    queued_roles = {
        role_key(j.company, j.title)
        for j in ctx.session.scalars(select(Job).where(Job.status == JobStatus.APPLIED))
    }
    best = ctx.session.scalars(
        select(Job).where(Job.status == JobStatus.MATCHED, *([Job.source.in_(sources)] if sources else []))
        .order_by(Job.priority.desc().nulls_last()).limit(limit * 12)
    ).all()
    for job in best:
        if ctx.run.apps_queued - before >= limit:
            break
        if job.application is not None:
            continue
        if ctx.profile.is_blacklisted(job.company):
            job.status, job.skip_reason = JobStatus.SKIPPED, "On your never-apply list"
            continue
        off = off_role(job, ctx.profile)  # found before you changed what you want
        if off:
            job.status, job.skip_reason = JobStatus.SKIPPED, off
            continue
        if focus and job.role_family not in focus and others >= other_cap:
            continue  # enough non-focus roles this run; they wait for a later run
        key = role_key(job.company, job.title)
        if key in queued_roles:
            job.status = JobStatus.SKIPPED
            job.skip_reason = "Same role at this company is already queued (another location)"
            continue
        queued_roles.add(key)
        tracker.create_application(ctx.session, job, ctx.profile)
        ctx.run.apps_queued += 1
        if focus and job.role_family not in focus:
            others += 1
    ctx.session.commit()


def run_discovery(factory: sessionmaker[Session], settings: Settings, *, run_id: int | None = None,
                  trigger: str = "manual", matcher: Matcher | None = None, client: httpx.Client | None = None,
                  boards: list[CompanyBoard] | None = None, jobboards: list[str] | None = None,
                  board_client: httpx.Client | None = None,
                  on_progress: Callable[[str], None] | None = None) -> int:
    session = factory()
    run = session.get(DiscoveryRun, run_id) if run_id else None
    if run is None:
        run = DiscoveryRun(trigger=trigger, status="running", errors=[])
        session.add(run)
        session.commit()
    run_id = run.id
    try:
        profile, raw_profile = load_profile_with_raw(settings.profile_path)
        ctx = _Ctx(session, run, profile, on_progress)
        boards = boards if boards is not None else [b for b in load_companies(settings.companies_path) if b.enabled]
        own_client = client is None
        client = client or make_client()
        try:
            # Sites the app applies to by itself come first: their matches are queued (and applied to) right away,
            # while the rest of the search goes on. A quick search checks only these.
            quick = run.trigger == QUICK
            first = [b for b in boards if b.ats in APP_SOURCES]
            rest = [] if quick else [b for b in boards if b.ats not in APP_SOURCES]
            total = len(first) + len(rest)
            if first:
                scan_boards(ctx, first, client, 0, total)
            if first and (quick or profile.settings.apply_as_found):
                matcher = matcher or build_matcher(profile, raw_profile, session)
                match_new_jobs(ctx, matcher)
                queue_best(ctx, APP_SOURCES)
            scan_boards(ctx, rest, client, len(first), total)
            if quick:
                jobboards = []
            if jobboards is None:
                wanted = set((raw_profile.get("search") or {}).get("boards") or [])
                on = set(profile.settings.platforms or [])
                jobboards = [b for b in BOARDS if b in wanted and b in on]
            if jobboards:
                plan = search_plan(profile, raw_profile)
                board_client = board_client or httpx.Client(timeout=30, follow_redirects=True)
                for name in jobboards:
                    ctx.progress(f"Searching {name.title()} (public pages, no login)")
                    try:
                        scan_jobboard(ctx, name, plan, board_client)
                    except (httpx.HTTPError, ValueError) as exc:
                        session.rollback()
                        ctx.error(f"{name.title()}: {exc}")
                        session.commit()
        finally:
            if own_client:
                client.close()
        if not quick:
            matcher = matcher or build_matcher(profile, raw_profile, session)
            match_new_jobs(ctx, matcher)
            queue_best(ctx)
        # don't suggest postings that closed, or that only take people already living in another city
        ctx.progress("Checking that waiting jobs are still open")
        try:
            from app import openness

            openness.skip_locked_jobs(session, profile)
            gone = openness.sweep(session, profile, limit=20 if quick else 150)
            if gone["closed"] or gone["location"]:
                ctx.error(f"Removed {gone['closed']} closed posting(s) and {gone['location']} only open to people "
                          f"living elsewhere")
        except Exception as exc:  # noqa: BLE001  (never fails the search)
            session.rollback()
            log.warning("Open-postings check failed: %s", exc)
        if run.apps_queued:
            from app.notify import notify

            notify(session, list(profile.settings.notifications or []), f"discovery:{run.id}",
                   f"{run.apps_queued} new job{'s' if run.apps_queued != 1 else ''} to apply to",
                   f"Found {run.jobs_new} new jobs, {run.jobs_matched} good matches. Open the dashboard to apply.",
                   path="/jobs")
        run.status = "done"
        run.progress = None
        run.finished_at = utcnow()
        session.commit()
        return run.id
    except Exception as exc:
        session.rollback()
        failed = session.get(DiscoveryRun, run_id)
        if failed:
            failed.status = "failed"
            failed.progress = None
            failed.finished_at = utcnow()
            failed.errors = [*(failed.errors or []), f"Run failed: {exc}"][:MAX_ERRORS]
            session.commit()
        raise
    finally:
        session.close()


def main() -> None:
    from app.config import get_settings
    from app.db import init_db, make_engine, make_session_factory

    logging.basicConfig(level=logging.WARNING)
    settings = get_settings()
    engine = make_engine(settings.database_url)
    init_db(engine)
    factory = make_session_factory(engine)
    run_id = run_discovery(factory, settings, trigger="cli", on_progress=lambda m: print(m, flush=True))
    with factory() as s:
        r = s.get(DiscoveryRun, run_id)
        print(f"\nDone: {r.companies_checked} companies, {r.jobs_seen} jobs seen, {r.jobs_new} new, "
              f"{r.jobs_matched} matched, {r.jobs_skipped} skipped, {r.apps_queued} queued "
              f"(matcher: {r.matcher}, AI requests: {r.ai_requests})")
        for e in r.errors or []:
            print("  !", e, file=sys.stderr)


if __name__ == "__main__":
    main()
