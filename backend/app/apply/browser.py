"""A real Chrome window with its own profile folder (data/browser-profile), separate from your normal Chrome.

Sign-ins you make in this window (e.g. LinkedIn, for Phase 3b) stay there; the app never sees or stores passwords.
"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path


@contextmanager
def browser_session(profile_dir: Path, *, headless: bool = False):
    from playwright.sync_api import sync_playwright

    profile_dir.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        kwargs = dict(headless=headless, viewport={"width": 1280, "height": 900}, accept_downloads=False)
        try:
            ctx = pw.chromium.launch_persistent_context(str(profile_dir), channel="chrome", **kwargs)
        except Exception:  # noqa: BLE001  (Chrome not installed: fall back to Playwright's Chromium)
            ctx = pw.chromium.launch_persistent_context(str(profile_dir), **kwargs)
        ctx.set_default_timeout(15000)
        try:
            yield ctx
        finally:
            ctx.close()
