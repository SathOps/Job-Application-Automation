"""FastAPI app: serves the API and, once built, the dashboard itself on the same port."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api import router
from app.assist import router as assist_router
from app.mail.api import router as mail_router
from app.mail.watcher import MailWatcher
from app.config import Settings, get_settings
from app.db import init_db, make_engine, make_session_factory
from app.apply.runner import ApplyRunner
from app.scheduler import DiscoveryRunner
from app.apply.schedule import InstantFill, OvernightFill


def create_app(settings: Settings | None = None, *, schedule: bool | None = None) -> FastAPI:
    settings = settings or get_settings()
    engine = make_engine(settings.database_url)
    init_db(engine)
    factory = make_session_factory(engine)
    runner = DiscoveryRunner(factory, settings)
    apply_runner = ApplyRunner(factory, settings)
    mail_watcher = MailWatcher(factory, settings)
    overnight = OvernightFill(factory, settings, apply_runner)
    instant = InstantFill(factory, settings, apply_runner)
    if schedule is None:
        schedule = os.environ.get("JOBAPP_SCHEDULER", "1") != "0"

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        runner.mark_interrupted_runs()
        apply_runner.mark_interrupted_runs()
        if schedule:
            runner.start_schedule()
            mail_watcher.start_schedule()
            overnight.start_schedule()
            instant.start_schedule()
        yield
        runner.stop()
        mail_watcher.stop()
        overnight.stop()
        instant.stop()

    app = FastAPI(title="Job Application Automation", version="0.2.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = factory
    app.state.runner = runner
    app.state.apply_runner = apply_runner
    app.state.mail_watcher = mail_watcher
    app.state.overnight = overnight
    app.state.instant = instant

    # The Vite dev server runs on 5173; in normal use the dashboard is served from this app.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(router)
    app.include_router(assist_router)
    app.include_router(mail_router)

    dist = settings.frontend_dist
    if (dist / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):  # noqa: ARG001
            candidate = dist / path
            if path and candidate.is_file() and dist in candidate.resolve().parents:
                return FileResponse(candidate)
            # never cache the page itself: after an update it must point at the new asset files
            return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})

    return app
# Run with: uv run uvicorn app.main:create_app --factory --port 8000
