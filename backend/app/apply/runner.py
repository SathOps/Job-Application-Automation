"""The form filler: opens queued applications in a Chrome window and fills them in.

Auto-submit (on since 2026-11-28, settings.submitting: safe) lives in app/apply/submit.py: on no-login career sites,
forms answered entirely from your profile / saved answers are submitted there; everything else is left for you.

For each queued application it uploads the resume, fills every field it can (answer bank → profile → Gemini),
saves a screenshot and the answers it used, and leaves the filled form open in its own tab. You check each
tab and press Submit yourself. While the window is open the app watches the tabs, and when a site shows its
"application submitted" page after you submit, it marks that application as submitted for you.

A form with a question you haven't answered before is closed and paused until you answer it on the
Questions page; a site the app can't fill yet is handed to you.

There is deliberately no code HERE that clicks anything: submit.py is the only place a Submit button is pressed.
"""

from __future__ import annotations

import logging
import random
import re
import threading
import time
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app import tracker
from app.apply import platforms
from app.apply import submit as autosubmit
from app.apply.answers import AnswerEngine, AnswerWriter, JobContext
from app.apply.fill import fill_field
from app.apply.formscan import Field, scan
from app.config import Settings
from app.filters import INDIA
from app.matcher import gemini_settings
from app.models import AppSetting, AppStatus, Application, ApplyRun, FilledAnswer, Job, SubmitMode, utcnow
from app.profile import Profile, load_profile_with_raw

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
WATCH_HOURS = 3  # how long the filled tabs are watched for your submissions before the app lets go
MORE_SECONDS = 20  # while tabs are open, how often to look for newly queued jobs
STALL_MINUTES = 15  # one form taking longer than this means Chrome froze (e.g. the Mac slept mid-run)
DEFAULTS = {"apply_batch_size": "10"}
WINDOW_CLOSED = re.compile(r"(page|context|browser) has been closed|target closed|browser has disconnected", re.I)


def get_setting(session: Session, key: str) -> str:
    row = session.get(AppSetting, key)
    return row.value if row else DEFAULTS[key]


def set_setting(session: Session, key: str, value: str) -> None:
    row = session.get(AppSetting, key)
    if row:
        row.value = value
    else:
        session.add(AppSetting(key=key, value=value))
    session.flush()


class Outcome:
    FILLED = "filled"    # left open for you to submit
    SUBMITTED = "submitted"  # auto-submitted (no-login site, no AI answers) and confirmed by the site
    PAUSED = "paused"    # waiting on your answers, or a site the app can't fill
    FAILED = "failed"


def _job_context(job: Job) -> JobContext:
    return JobContext(company=job.company, title=job.title, location=job.location or "",
                      description=job.description or "", job_type=job.job_type.value,
                      is_india=bool(INDIA.search(job.location or "")), role_family=job.role_family)


def fill_form(page, fields: list[Field], engine: AnswerEngine, resume: str | None):  # noqa: ANN001
    """Fill every field. Returns (log rows, unresolved required fields with their options)."""
    rows, unresolved = [], []
    engine.see(fields)
    for pos, f in enumerate(fields):
        label = f.clean_label or f.name or "(unlabelled field)"
        ans = engine.answer(f)
        engine.session.commit()  # "times used" and the AI count: saved now, not held while the page is filled
        if ans is not None and ans.value == "RESUME" and resume is None:
            rows.append(dict(position=pos, label=label, kind=f.kind, required=f.required, value=None,
                             source="missing", note="Resume not in resumes/ yet: attach it yourself before submitting"))
            continue
        if ans is not None and ans.value == "SKIP":
            rows.append(dict(position=pos, label=label, kind=f.kind, required=f.required, value=None,
                             source="skipped", note=ans.note))
            continue
        if ans is None:
            if f.required:
                unresolved.append((f, f.options))
                rows.append(dict(position=pos, label=label, kind=f.kind, required=True, value=None, source="missing",
                                 note="No saved answer: you'll be asked"))
            else:
                rows.append(dict(position=pos, label=label, kind=f.kind, required=False, value=None, source="skipped",
                                 note="Optional: left blank"))
            continue
        res = fill_field(page, f, ans.value, resume_path=resume)
        if not res.ok and res.options and f.kind in ("combobox", "select", "radio", "checkbox_group"):
            # your answer isn't in this list: the same fact in other words, or the AI's pick among the real options
            f.options = [o for o in res.options if o]
            alt = engine.other_choice(f, ans)
            if alt is not None:
                again = fill_field(page, f, alt.value, resume_path=resume)
                if again.ok:
                    res, ans = again, alt
        if res.ok:
            rows.append(dict(position=pos, label=label, kind=f.kind, required=f.required, value=res.value,
                             source=ans.source, note=ans.note))
        else:
            if f.required:
                unresolved.append((f, res.options or f.options))
            rows.append(dict(position=pos, label=label, kind=f.kind, required=f.required, value=None,
                             source="error" if f.required else "skipped", note=res.reason))
    return rows, unresolved


class ApplyContext:
    def __init__(self, session: Session, run: ApplyRun, profile: Profile, raw: dict, settings: Settings,
                 writer: AnswerWriter | None, on_progress=None):  # noqa: ANN001
        self.session, self.run, self.profile, self.raw = session, run, profile, raw
        self.settings, self.writer, self.on_progress = settings, writer, on_progress
        self.shots = settings.data_dir / "screenshots"
        self.shots.mkdir(parents=True, exist_ok=True)
        self.last_progress = time.monotonic()  # doesn't advance while the Mac sleeps, so sleeping isn't a stall
        self.stalled = threading.Event()
        self.closed = False  # you closed the Chrome window

    def progress(self, msg: str) -> None:
        self.last_progress = time.monotonic()
        self.run.progress = msg[:300]
        self.session.commit()
        if self.on_progress:
            self.on_progress(msg)

    def error(self, msg: str) -> None:
        self.run.errors = [*(self.run.errors or []), msg[:300]][:50]


def name_tab(page, job: Job) -> None:  # noqa: ANN001
    """Start the tab's title with the company. Sites write only "Job Application for Design Intern", so with several
    tabs open a security code ended up in another company's form (Stripe's in Landor's, 2026-12-20)."""
    try:
        page.evaluate("(t) => { document.title = t }", f"{job.company} – {job.title}")
    except Exception:  # noqa: BLE001 - only a label: never a reason to lose a filled form
        pass


def process_application(ctx: ApplyContext, browser, app: Application):  # noqa: ANN001
    """Fill one application. Returns (outcome, page) — the page stays open only when the form is ready for you."""
    job = app.job
    s = ctx.session
    url = platforms.apply_url(job)
    plat = platforms.platform_for(job)
    if not url or not plat:
        tracker.set_status(s, app, AppStatus.NEEDS_REVIEW,
                           f"{job.source.title()} forms aren't supported yet: open the posting and apply yourself")
        return Outcome.PAUSED, None

    resume = None
    if app.resume_file:
        path = ctx.settings.project_root / app.resume_file
        resume = str(path) if path.is_file() else None

    app.attempts = (app.attempts or 0) + 1
    s.commit()  # never keep the database locked while a page loads or the AI writes: a search may be running too
    page = browser.new_page()
    keep_open = False
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_selector(plat.ready, timeout=25000)
        page.wait_for_timeout(1500)
        engine = AnswerEngine(ctx.profile, ctx.raw, s, _job_context(job), ctx.writer)

        fields = scan(page)
        files = [f for f in fields if f.kind == "file"]
        rows, unresolved = fill_form(page, files, engine, resume)  # resume first: some sites pre-fill from it
        if files:
            page.wait_for_timeout(3000)
        others = [f for f in scan(page) if f.kind != "file"]
        more_rows, more_unresolved = fill_form(page, others, engine, resume)
        rows += [dict(r, position=r["position"] + len(rows)) for r in more_rows]
        unresolved += more_unresolved

        shot = ctx.shots / f"app-{app.id}.png"
        page.screenshot(path=str(shot), full_page=True)
        app.answers.clear()
        s.flush()
        for r in rows:
            app.answers.append(FilledAnswer(**r))
        app.screenshot = str(shot.relative_to(ctx.settings.data_dir))
        app.filled_at = utcnow()
        s.commit()

        if unresolved:
            for f, options in unresolved:
                tracker.ask(s, f.clean_label, field_type=f.kind, options=options or None, application=app)
            n = len(unresolved)
            tracker.set_status(s, app, AppStatus.NEEDS_INPUT,
                               f"Paused on {n} question{'s' if n > 1 else ''} you haven't answered before")
            return Outcome.PAUSED, None

        filled = sum(1 for r in rows if r["value"])
        msg = f"Filled {filled} fields in Chrome: check the tab and press Submit yourself"
        if resume is None:
            msg += " (attach your resume first: it isn't in resumes/ yet)"
        if autosubmit.enabled(ctx.profile.settings.submitting):
            held = autosubmit.why_not(job.source, rows, resume, in_india=_job_context(job).is_india)
            if held is None:
                ok, what = autosubmit.submit(page, job.source)
                if ok:
                    page.screenshot(path=str(ctx.shots / f"app-{app.id}-submitted.png"), full_page=True)
                    app.submit_mode = SubmitMode.AUTO
                    tracker.set_status(s, app, AppStatus.SUBMITTED, what)
                    return Outcome.SUBMITTED, None
                msg += f". Auto-submit stopped: {what}"
                try:  # what the page showed, so a missed confirmation can be looked at later
                    page.screenshot(path=str(ctx.shots / f"app-{app.id}-after-submit.png"), full_page=True)
                except Exception:  # noqa: BLE001
                    pass
            else:
                msg += f". Not auto-submitted: {held}"
        tracker.set_status(s, app, AppStatus.READY_TO_SUBMIT, msg)
        name_tab(page, job)
        keep_open = True
        return Outcome.FILLED, page
    except Exception as exc:  # noqa: BLE001
        reason = str(exc).splitlines()[0][:200]
        ctx.closed = ctx.closed or bool(WINDOW_CLOSED.search(reason))
        if ctx.stalled.is_set() or ctx.closed:  # Chrome froze or you closed it: not this form's fault, it stays lined up
            app.attempts -= 1
            return Outcome.FAILED, None
        ctx.error(f"{job.company} – {job.title}: {reason}")
        if app.attempts >= MAX_ATTEMPTS:
            tracker.set_status(s, app, AppStatus.FAILED, f"Couldn't fill the form: {reason}")
        return Outcome.FAILED, None
    finally:
        if not keep_open and not page.is_closed():
            page.close()


def check_submissions(ctx: ApplyContext, open_pages: dict[int, object]) -> list[int]:
    """Look at the tabs left open; mark applications you've submitted. Returns their ids.

    Tabs you closed without submitting are dropped from the watch (the application stays 'ready to submit').
    """
    done = []
    for app_id, page in list(open_pages.items()):
        try:
            if page.is_closed():
                open_pages.pop(app_id)
                continue
            body = page.inner_text("body", timeout=3000)[:20000]
            url = page.url
        except Exception:  # noqa: BLE001  (navigating right now, or the window was closed)
            continue
        if platforms.SUCCESS.search(body) or "confirmation" in url or url.rstrip("/").endswith("/thanks"):
            app = ctx.session.get(Application, app_id)
            if app and app.status == AppStatus.READY_TO_SUBMIT:
                tracker.set_status(ctx.session, app, AppStatus.SUBMITTED, "You submitted it (seen in the Chrome tab)")
                ctx.run.submitted += 1
                done.append(app_id)
            open_pages.pop(app_id)
    if done:
        ctx.session.commit()
    return done


def watch_open_tabs(ctx: ApplyContext, open_pages: dict[int, object], stop: threading.Event | None = None,
                    poll: float = 3.0, max_seconds: float = WATCH_HOURS * 3600, more=None) -> list:  # noqa: ANN001
    """Watch the open tabs until they're all submitted or closed. `more` (applying as jobs are found) is asked for
    newly queued applications now and then: when there are some, they're returned to be filled in the same window."""
    started = asked = time.monotonic()
    while open_pages and time.monotonic() - started < max_seconds and not (stop and stop.is_set()):
        n = len(open_pages)
        ctx.progress(f"Chrome is open with {n} filled form{'s' if n > 1 else ''}: check each tab and press Submit "
                     "yourself. Close the window when you're done.")
        check_submissions(ctx, open_pages)
        if not open_pages:
            break
        if more and time.monotonic() - asked >= MORE_SECONDS:
            asked = time.monotonic()
            found = more()
            if found:
                return found
        time.sleep(poll)
    return []


def run_apply(factory: sessionmaker[Session], settings: Settings, *, run_id: int | None = None, browser=None,  # noqa: ANN001
              limit: int | None = None, app_ids: list[int] | None = None, on_progress=None,  # noqa: ANN001
              watch: bool = True, stop: threading.Event | None = None, stall_seconds: float | None = None,
              kill=None) -> int:  # noqa: ANN001
    from app.apply.browser import browser_session, kill_browser

    profile_dir = settings.data_dir / "browser-profile"
    if stall_seconds is None and browser is None:
        stall_seconds = STALL_MINUTES * 60
    kill = kill or (lambda: kill_browser(profile_dir))

    s = factory()
    run = s.get(ApplyRun, run_id) if run_id else None
    if run is None:
        run = ApplyRun(mode="fill", status="running", errors=[])
        s.add(run)
        s.commit()
    run_id = run.id
    try:
        profile, raw = load_profile_with_raw(settings.profile_path)
        cfg = gemini_settings()
        writer = None
        if cfg["api_key"]:
            try:
                writer = AnswerWriter(raw, s, api_key=cfg["api_key"], model=cfg["model"], daily_limit=cfg["daily_limit"])
            except Exception as exc:  # noqa: BLE001
                run.errors = [f"Gemini unavailable, open-ended questions will be asked instead: {exc}"]
        ctx = ApplyContext(s, run, profile, raw, settings, writer, on_progress)
        batch = limit or int(get_setting(s, "apply_batch_size"))
        # Only company career sites: everything else is applied to with the extension, in your own Chrome.
        instant = profile.settings.apply_as_found and not app_ids and limit is None
        failed_now: set[int] = set()  # tried in this run and didn't work: not again until the next run

        def next_apps() -> list[Application]:
            stmt = (select(Application).join(Application.job)
                    .where(Application.status == AppStatus.QUEUED, Job.source.in_(platforms.APP_SOURCES)))
            if app_ids:
                stmt = stmt.where(Application.id.in_(app_ids))
            if failed_now:
                stmt = stmt.where(Application.id.not_in(failed_now))
            found = s.scalars(stmt.order_by(Job.priority.desc().nulls_last(), Application.id).limit(batch)
                              .execution_options(populate_existing=True)).all()
            if found and not app_ids:  # drop postings that closed (or only take locals elsewhere) before opening them
                try:
                    from app import openness

                    openness.sweep(s, profile, app_ids=[a.id for a in found], pause=0.2)
                    found = [a for a in found if a.status == AppStatus.QUEUED]
                except Exception as exc:  # noqa: BLE001
                    s.rollback()
                    log.warning("Open-postings check failed: %s", exc)
            return list(found)

        apps = next_apps()

        def watchdog(filling_done: threading.Event) -> None:
            while not filling_done.wait(min(30.0, stall_seconds / 4)):
                if time.monotonic() - ctx.last_progress > stall_seconds:
                    log.warning("Fill run %s: Chrome stopped responding, closing it", run_id)
                    ctx.stalled.set()
                    kill()
                    return

        def work(br) -> None:  # noqa: ANN001
            open_pages: dict[int, object] = {}
            todo, told = apps, (0, 0, 0)
            while todo:
                filling_done = threading.Event()
                if stall_seconds:
                    ctx.last_progress = time.monotonic()
                    threading.Thread(target=watchdog, args=(filling_done,), name=f"fill-{run_id}-watchdog",
                                     daemon=True).start()
                try:
                    fill_all(br, open_pages, todo)
                finally:
                    filling_done.set()
                if ctx.stalled.is_set():
                    ctx.error("Chrome stopped responding (the Mac probably went to sleep), so the app closed it. "
                              "Forms it hadn't finished are still lined up: press Fill forms now to try again.")
                    return
                if ctx.closed or (stop and stop.is_set()):
                    return
                todo = next_apps() if instant else []
                if not todo and watch and open_pages:
                    told = tell(told)
                    todo = watch_open_tabs(ctx, open_pages, stop, more=next_apps if instant else None)

        def fill_all(br, open_pages: dict[int, object], apps: list[Application]) -> None:  # noqa: ANN001
            for n, app in enumerate(apps, 1):
                if ctx.stalled.is_set() or (stop and stop.is_set()):
                    break
                ctx.progress(f"Filling {n}/{len(apps)}: {app.job.company} – {app.job.title}")
                old = open_pages.pop(app.id, None)  # filled again: its old tab (and that tab's code) is no use any more
                if old is not None and not old.is_closed():
                    old.close()
                outcome, page = process_application(ctx, br, app)
                if ctx.stalled.is_set() or ctx.closed:
                    break
                run.processed += 1
                if outcome == Outcome.SUBMITTED:
                    run.submitted += 1
                elif outcome == Outcome.FILLED:
                    run.practiced += 1  # column reused: forms filled and left open for you
                    open_pages[app.id] = page
                elif outcome == Outcome.PAUSED:
                    run.paused += 1
                else:
                    run.failed += 1
                    failed_now.add(app.id)
                s.commit()
                if n < len(apps):
                    time.sleep(random.uniform(2, 5))

        reported = [(0, 0, 0)]  # submitted, filled and paused counts you've been told about

        def tell(before: tuple[int, int, int]) -> tuple[int, int, int]:
            """Notify you about what's new since the last notification of this run (the first one is the usual one)."""
            now = (run.submitted, run.practiced, run.paused)
            submitted, filled, paused = (max(0, a - b) for a, b in zip(now, before, strict=True))
            if submitted or filled or paused:
                from app.notify import notify

                parts = []
                if submitted:
                    parts.append(f"{submitted} application{'s' if submitted != 1 else ''} submitted automatically")
                if filled:
                    parts.append(f"{filled} form{'s' if filled != 1 else ''} filled: check and submit them")
                if paused:
                    parts.append(f"{paused} waiting on your answers")
                page = "/applications?status=ready_to_submit" if filled else \
                    "/applications?status=submitted" if submitted and not paused else "/questions"
                key = f"fill:{run_id}" if before == (0, 0, 0) else f"fill:{run_id}:{sum(now)}"
                notify(s, list(profile.settings.notifications or []), key, "Forms ready for you" if filled or paused
                       else "Applications sent", "; ".join(parts) + ".", path=page)
            reported[0] = now
            return now

        if apps:
            if browser is not None:
                work(browser)
            else:
                # Always a visible window: you're the one who reviews and submits.
                with browser_session(settings.data_dir / "browser-profile", headless=False) as br:
                    work(br)
        tell(reported[0])
        run.status = "done"
        run.progress = None
        run.finished_at = utcnow()
        s.commit()
        return run_id
    except Exception as exc:
        s.rollback()
        r = s.get(ApplyRun, run_id)
        if r:
            r.status, r.progress, r.finished_at = "failed", None, utcnow()
            r.errors = [*(r.errors or []), f"Run failed: {exc}"][:50]
            s.commit()
        raise
    finally:
        s.close()


class ApplyRunner:
    """One fill run at a time, in a background thread (the browser lives in that thread)."""

    def __init__(self, factory: sessionmaker[Session], settings: Settings):
        self.factory, self.settings = factory, settings
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.running_id: int | None = None

    def mark_interrupted_runs(self) -> None:
        with self.factory() as s:
            for r in s.scalars(select(ApplyRun).where(ApplyRun.status == "running")):
                r.status, r.progress, r.finished_at = "failed", None, r.finished_at or utcnow()
                r.errors = [*(r.errors or []), "Interrupted: the app was closed during this run"]
            s.commit()

    def start(self, app_ids: list[int] | None = None) -> int | None:
        if not self._lock.acquire(blocking=False):
            return None
        try:
            with self.factory() as s:
                run = ApplyRun(mode="fill", status="running", errors=[], progress="Opening Chrome…")
                s.add(run)
                s.commit()
                run_id = run.id
        except Exception:
            self._lock.release()
            raise
        self.running_id = run_id
        self._stop.clear()

        def work() -> None:
            try:
                run_apply(self.factory, self.settings, run_id=run_id, app_ids=app_ids, stop=self._stop)
            except Exception:  # noqa: BLE001
                log.exception("Fill run %s failed", run_id)
            finally:
                self.running_id = None
                self._lock.release()

        threading.Thread(target=work, name=f"fill-{run_id}", daemon=True).start()
        return run_id

    def stop_watching(self) -> None:
        """Stop watching the open tabs (the Chrome window closes; filled forms not yet submitted are lost)."""
        self._stop.set()


def screenshot_path(settings: Settings, app: Application) -> Path | None:
    if not app.screenshot:
        return None
    p = (settings.data_dir / app.screenshot).resolve()
    return p if p.is_file() and settings.data_dir.resolve() in p.parents else None
