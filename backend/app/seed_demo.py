"""Fill a SEPARATE demo database with made-up applications, to preview the dashboard.

Never touches your real tracker:
    JOBAPP_DB=../data/demo.db uv run python -m app.seed_demo
The companies and jobs below are invented examples.
"""

from __future__ import annotations

import os
import random
import sys
from datetime import timedelta
from pathlib import Path

from app import tracker
from app.config import get_settings
from app.db import init_db, make_engine, make_session_factory
from app.models import AppStatus, JobStatus, JobType, utcnow
from app.profile import load_profile

COMPANIES = [
    ("Northwind Labs", "greenhouse"), ("Acme Robotics", "lever"), ("Bluefin AI", "ashby"),
    ("Kestrel Systems", "greenhouse"), ("Orbit Analytics", "lever"), ("Lumen Health", "ashby"),
    ("Papaya Fintech", "linkedin"), ("Quartz Mobility", "naukri"), ("Tidal Commerce", "internshala"),
    ("Monsoon Games", "wellfound"), ("Saffron Studio", "unstop"), ("Google", "career_site"),
    ("NVIDIA", "career_site"), ("Vertex Cloud", "greenhouse"), ("Delta Learning", "lever"),
]
TITLES = {
    "agentic_ai_engineer": ["Agentic AI Engineer Intern", "LLM Agents Engineer (Fresher)"],
    "ai_ml_engineer": ["AI/ML Engineer Intern", "Associate AI Engineer"],
    "software_engineer": ["Software Engineer Intern", "SDE I (2027 Graduates)"],
    "ml_engineer": ["Machine Learning Intern", "ML Engineer, Computer Vision"],
    "full_stack_developer": ["Full Stack Developer Intern", "Frontend Engineer (React)"],
    "graphic_designer": ["Graphic Design Intern"],
    "ui_ux_designer": ["UI/UX Design Intern", "Product Designer (Fresher)"],
    "product_executive": ["Associate Product Executive"],
}
LOCATIONS = ["Hyderabad", "Hyderabad (Hybrid)", "Bangalore", "Pune", "Remote, India", "Delhi NCR", "London, UK"]
QUESTIONS = [
    "Why do you want to work at this company?",
    "Describe a project where you used LangChain in production.",
    "What is your expected stipend?",
    "Are you comfortable working night shifts for US clients?",
]


def main() -> None:
    settings = get_settings()
    db_file = Path(settings.database_url.removeprefix("sqlite:///"))
    if db_file.name == "tracker.db" and "--yes-real-db" not in sys.argv:
        sys.exit("Refusing to seed your real tracker. Set JOBAPP_DB to a demo file, e.g. JOBAPP_DB=../data/demo.db")
    if db_file.exists():
        db_file.unlink()
    rng = random.Random(7)
    engine = make_engine(settings.database_url)
    init_db(engine)
    profile = load_profile(settings.profile_path)
    session = make_session_factory(engine)()
    now = utcnow()
    families = [f.key for f in profile.targeting.role_families]
    weights = [8, 7, 6, 4, 4, 2, 2, 1]
    created = []
    for i in range(64):
        company, source = rng.choice(COMPANIES)
        fam = rng.choices(families, weights=weights)[0]
        found = now - timedelta(days=rng.randint(0, 29), hours=rng.randint(0, 20))
        job, _ = tracker.upsert_job(
            session, source=source, external_id=f"demo-{i}", url=f"https://example.com/jobs/{i}",
            company=company, title=rng.choice(TITLES[fam]), location=rng.choice(LOCATIONS),
            job_type=rng.choice([JobType.INTERNSHIP, JobType.INTERNSHIP, JobType.FULL_TIME]),
            compensation=rng.choice(["₹20,000/month", "₹15,000/month", "₹4.5 LPA", None]),
            role_family=fam, match_score=round(rng.uniform(0.55, 0.96), 2),
            match_reason="Demo data", status=JobStatus.MATCHED, discovered_at=found,
        )
        app = tracker.create_application(session, job, profile)
        app.created_at = found
        created.append((app, found))
    for i in range(18):  # filtered-out jobs, for the "skipped" count
        tracker.upsert_job(session, source="linkedin", external_id=f"skip-{i}", url=f"https://example.com/s/{i}",
                           company="Example Corp", title="Sales Development Representative",
                           status=JobStatus.SKIPPED, skip_reason="Role on your never-apply list")

    for app, found in created:
        roll = rng.random()
        t = found + timedelta(hours=rng.randint(1, 30))
        if app.submit_mode.value == "manual" and roll < 0.5:
            tracker.set_status(session, app, AppStatus.READY_TO_SUBMIT, "Form filled; press Submit on the site", at=t)
            continue
        if app.submit_mode.value == "review" and roll < 0.5:
            tracker.set_status(session, app, AppStatus.NEEDS_REVIEW, "Dream company: waiting for your review", at=t)
            continue
        if roll < 0.12:
            tracker.set_status(session, app, AppStatus.NEEDS_INPUT, "Paused on a new question", at=t)
            tracker.record_question(session, rng.choice(QUESTIONS), field_type="textarea", application=app)
            continue
        if roll < 0.18:
            continue  # still queued
        if roll < 0.21:
            tracker.set_status(session, app, AppStatus.FAILED, "Form layout not recognised", at=t)
            continue
        if app.status != AppStatus.SUBMITTED:
            if app.submit_mode.value == "manual":
                tracker.set_status(session, app, AppStatus.READY_TO_SUBMIT, "Form filled", at=t)
            tracker.set_status(session, app, AppStatus.SUBMITTED, "Submitted", at=t + timedelta(minutes=5))
        later = t + timedelta(days=rng.randint(2, 9))
        if later > now:
            continue
        outcome = rng.random()
        if outcome < 0.25:
            tracker.set_status(session, app, AppStatus.REJECTED, "Rejection email detected", at=later)
        elif outcome < 0.37:
            tracker.set_status(session, app, AppStatus.INTERVIEW, "Interview invite detected", at=later)
            if rng.random() < 0.25 and later + timedelta(days=5) < now:
                tracker.set_status(session, app, AppStatus.OFFER, "Offer email detected",
                                   at=later + timedelta(days=5))
    q = tracker.record_question(session, "Do you have experience with Kubernetes?", field_type="radio",
                                options=["Yes", "No"])
    tracker.answer_question(session, q, "No")
    session.commit()
    print(f"Demo data written to {db_file}")


if __name__ == "__main__":
    os.environ.setdefault("PYTHONHASHSEED", "0")
    main()
