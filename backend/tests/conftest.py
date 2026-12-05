from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import init_db, make_engine, make_session_factory
from app.main import create_app
from app.profile import load_profile

FIXTURE_PROFILE = Path(__file__).parent / "fixtures" / "profile.yaml"
os.environ["JOBAPP_SCHEDULER"] = "0"
os.environ["JOBAPP_OFFLINE"] = "1"  # the open-postings check never reaches real job sites in tests
# Never use your real keys or Gmail in tests: empty values also stop .env from filling them in.
for _key in ("GEMINI_API_KEY", "GMAIL_ADDRESS", "GMAIL_APP_PASSWORD", "NOTIFY_EMAIL_TO"):
    os.environ[_key] = ""


@pytest.fixture
def settings(tmp_path):
    resumes = tmp_path / "resumes"
    resumes.mkdir()
    (resumes / "ai-ml-engineer.pdf").write_bytes(b"%PDF-1.4 test")
    return replace(
        get_settings(),
        data_dir=tmp_path,
        profile_path=FIXTURE_PROFILE,
        resumes_dir=resumes,
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        frontend_dist=tmp_path / "no-dist",
        companies_path=tmp_path / "companies.yaml",
    )


@pytest.fixture
def profile():
    return load_profile(FIXTURE_PROFILE)


@pytest.fixture
def session(settings):
    engine = make_engine(settings.database_url)
    init_db(engine)
    s = make_session_factory(engine)()
    yield s
    s.close()
    engine.dispose()


@pytest.fixture
def client(settings):
    app = create_app(settings)
    with TestClient(app) as c:
        c.app_state = app.state
        yield c
    app.state.engine.dispose()


@pytest.fixture(scope="module")
def browser():
    """A headless Chrome shared by the tests in one file (skipped if there's no Chrome)."""
    pw_api = pytest.importorskip("playwright.sync_api")
    with pw_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch(channel="chrome", headless=True)
        except Exception:  # noqa: BLE001
            try:
                b = pw.chromium.launch(headless=True)
            except Exception:  # noqa: BLE001
                pytest.skip("no Chrome/Chromium available")
        ctx = b.new_context()
        yield ctx
        b.close()
